import os
from datetime import datetime, timedelta
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, send_file
from flask_sqlalchemy import SQLAlchemy
from werkzeug.utils import secure_filename
import csv
import io
import smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

app = Flask(__name__)
app.config['SECRET_KEY'] = os.environ.get('SECRET_KEY', 'change-this-in-production')
app.config['SQLALCHEMY_DATABASE_URI'] = 'sqlite:///home_health_v2.db'
app.config['SQLALCHEMY_TRACK_MODIFICATIONS'] = False
app.config['UPLOAD_FOLDER'] = 'uploads'
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB

# Email config (set these in environment or .env for real use)
app.config['MAIL_SERVER'] = os.environ.get('MAIL_SERVER', 'smtp.gmail.com')
app.config['MAIL_PORT'] = int(os.environ.get('MAIL_PORT', 587))
app.config['MAIL_USERNAME'] = os.environ.get('MAIL_USERNAME', '')
app.config['MAIL_PASSWORD'] = os.environ.get('MAIL_PASSWORD', '')
app.config['MAIL_USE_TLS'] = True

db = SQLAlchemy(app)
os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)

# ==================== MODELS ====================

class Employee(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    pin = db.Column(db.String(10), unique=True, nullable=False)
    phone = db.Column(db.String(20))
    email = db.Column(db.String(120))
    hourly_rate = db.Column(db.Float, default=15.0)
    expected_weekly_hours = db.Column(db.Float, default=40.0)
    # Bank / Direct Deposit
    bank_name = db.Column(db.String(100))
    account_number = db.Column(db.String(50))  # last 4 or masked in UI
    routing_number = db.Column(db.String(20))
    active = db.Column(db.Boolean, default=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    visits = db.relationship('Visit', backref='employee', lazy=True)
    assignments = db.relationship('Assignment', backref='employee', lazy=True)
    payments = db.relationship('Payment', backref='employee', lazy=True)
    manual_sheets = db.relationship('ManualSheet', backref='employee', lazy=True)

class Client(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(120), nullable=False)
    phone = db.Column(db.String(20))
    address = db.Column(db.String(200))
    medicaid_id = db.Column(db.String(20))
    authorized_weekly_hours = db.Column(db.Float, default=0.0)
    service_type = db.Column(db.String(100), default='Personal Care')
    is_evv_required = db.Column(db.Boolean, default=True)
    active = db.Column(db.Boolean, default=True)

    visits = db.relationship('Visit', backref='client', lazy=True)
    assignments = db.relationship('Assignment', backref='client', lazy=True)

class Assignment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey('client.id'), nullable=False)
    expected_hours_per_week = db.Column(db.Float, default=0.0)
    notes = db.Column(db.Text)
    active = db.Column(db.Boolean, default=True)

class Visit(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    client_id = db.Column(db.Integer, db.ForeignKey('client.id'), nullable=False)
    clock_in = db.Column(db.DateTime, nullable=False)
    clock_out = db.Column(db.DateTime)
    method = db.Column(db.String(20), default='telephony')
    caller_id = db.Column(db.String(20))
    location_verified = db.Column(db.Boolean, default=False)
    service_type = db.Column(db.String(100))
    notes = db.Column(db.Text)
    is_manual_override = db.Column(db.Boolean, default=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    @property
    def hours(self):
        if self.clock_in and self.clock_out:
            return round((self.clock_out - self.clock_in).total_seconds() / 3600, 2)
        return 0.0

    @property
    def evv_elements(self):
        """Returns the 6 PA EVV required elements and whether each is captured."""
        client = self.client
        if not client or not client.is_evv_required:
            return None  # Not required
        return {
            'service_type': bool(self.service_type or (client.service_type if client else None)),
            'individual_receiving': bool(self.client_id),
            'date_of_service': bool(self.clock_in),
            'location': self.location_verified,
            'individual_providing': bool(self.employee_id),
            'time_begin_end': bool(self.clock_in and self.clock_out),
        }

    @property
    def is_evv_compliant(self):
        elements = self.evv_elements
        if elements is None:
            return True  # Not required
        return all(elements.values())

class ManualSheet(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    filename = db.Column(db.String(200))
    uploaded_at = db.Column(db.DateTime, default=datetime.utcnow)
    notes = db.Column(db.Text)
    overrides_week_start = db.Column(db.Date)  # which week this overrides

class Payment(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    employee_id = db.Column(db.Integer, db.ForeignKey('employee.id'), nullable=False)
    week_start = db.Column(db.Date)
    hours = db.Column(db.Float)
    gross_pay = db.Column(db.Float)
    eft_number = db.Column(db.String(50))
    sent_date = db.Column(db.DateTime)
    status = db.Column(db.String(20), default='Pending')  # Pending, Sent, Failed
    notes = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

# ==================== HELPERS ====================

def get_week_range(dt=None):
    if dt is None:
        dt = datetime.utcnow()
    start = dt - timedelta(days=dt.weekday())
    start = start.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=7)
    return start, end

def calculate_employee_hours(employee_id, start, end):
    visits = Visit.query.filter(
        Visit.employee_id == employee_id,
        Visit.clock_in >= start,
        Visit.clock_in < end,
        Visit.clock_out.isnot(None)
    ).all()
    return sum(v.hours for v in visits)

def send_hours_alert(employee, hours, expected):
    if not employee.email or not app.config['MAIL_USERNAME']:
        return False
    try:
        msg = MIMEMultipart()
        msg['From'] = app.config['MAIL_USERNAME']
        msg['To'] = employee.email
        msg['Subject'] = 'Hours Alert - Action Required'
        body = f"""Hello {employee.name},

Your recorded hours this week are {hours:.2f}, but your expected hours are {expected:.2f}.

Please review your schedule and clock times. If this is incorrect, contact the office or upload a manual timesheet.

Thank you,
Home Health Payroll Team"""
        msg.attach(MIMEText(body, 'plain'))
        server = smtplib.SMTP(app.config['MAIL_SERVER'], app.config['MAIL_PORT'])
        server.starttls()
        server.login(app.config['MAIL_USERNAME'], app.config['MAIL_PASSWORD'])
        server.send_message(msg)
        server.quit()
        return True
    except Exception as e:
        print(f"Email failed: {e}")
        return False

# ==================== ROUTES ====================

@app.route('/')
def dashboard():
    employees = Employee.query.filter_by(active=True).all()
    open_visits = Visit.query.filter_by(clock_out=None).all()
    start, end = get_week_range()
    flags = []
    weekly_summary = []

    for emp in employees:
        hours = calculate_employee_hours(emp.id, start, end)
        expected = emp.expected_weekly_hours
        # Red if under or over (outside 5% tolerance for display, but flag both)
        if abs(hours - expected) > 0.1:  # any meaningful difference
            status = 'OFF'
            flags.append({'employee': emp.name, 'hours': hours, 'expected': expected, 'email': emp.email})
            # Auto-email (optional - only if configured)
            # send_hours_alert(emp, hours, expected)
        else:
            status = 'ON TARGET'
        weekly_summary.append({
            'name': emp.name,
            'hours': round(hours, 2),
            'expected': expected,
            'status': status,
            'id': emp.id
        })

    return render_template('dashboard.html',
                           open_visits=open_visits,
                           weekly_summary=weekly_summary,
                           flags=flags,
                           week_start=start.strftime('%Y-%m-%d'))

def safe_float(value, default=0.0):
    try:
        if value is None or value == '':
            return default
        return float(value)
    except (ValueError, TypeError):
        return default

@app.route('/employees', methods=['GET', 'POST'])
def employees():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        pin = request.form.get('pin', '').strip()
        if not name or not pin:
            flash('Name and PIN are required', 'error')
            return redirect(url_for('employees'))
        emp = Employee(
            name=name,
            pin=pin,
            phone=request.form.get('phone') or None,
            email=request.form.get('email') or None,
            hourly_rate=safe_float(request.form.get('hourly_rate'), 15.0),
            expected_weekly_hours=safe_float(request.form.get('expected_weekly_hours'), 40.0),
            bank_name=request.form.get('bank_name') or None,
            account_number=request.form.get('account_number') or None,
            routing_number=request.form.get('routing_number') or None
        )
        try:
            db.session.add(emp)
            db.session.commit()
            flash('Employee added')
        except Exception:
            db.session.rollback()
            flash('Error: PIN may already exist', 'error')
        return redirect(url_for('employees'))
    employees = Employee.query.all()
    return render_template('employees.html', employees=employees)

@app.route('/employee/<int:id>/delete', methods=['POST'])
def delete_employee(id):
    emp = Employee.query.get_or_404(id)
    db.session.delete(emp)
    db.session.commit()
    flash('Employee deleted')
    return redirect(url_for('employees'))

@app.route('/clients', methods=['GET', 'POST'])
def clients():
    if request.method == 'POST':
        name = request.form.get('name', '').strip()
        if not name:
            flash('Client name is required', 'error')
            return redirect(url_for('clients'))
        is_evv = 'is_evv_required' in request.form
        phone = request.form.get('phone') or None
        if is_evv and not phone:
            flash('Phone number is required for EVV clients', 'error')
            return redirect(url_for('clients'))
        client = Client(
            name=name,
            phone=phone,
            address=request.form.get('address') or None,
            medicaid_id=request.form.get('medicaid_id') or None,
            authorized_weekly_hours=safe_float(request.form.get('authorized_weekly_hours'), 0.0),
            service_type=request.form.get('service_type') or 'Personal Care',
            is_evv_required=is_evv
        )
        db.session.add(client)
        db.session.commit()
        flash('Client added')
        return redirect(url_for('clients'))
    clients = Client.query.all()
    return render_template('clients.html', clients=clients)

@app.route('/client/<int:id>/delete', methods=['POST'])
def delete_client(id):
    client = Client.query.get_or_404(id)
    db.session.delete(client)
    db.session.commit()
    flash('Client deleted')
    return redirect(url_for('clients'))

@app.route('/assignments', methods=['GET', 'POST'])
def assignments():
    if request.method == 'POST':
        assignment = Assignment(
            employee_id=request.form['employee_id'],
            client_id=request.form['client_id'],
            expected_hours_per_week=safe_float(request.form.get('expected_hours_per_week'), 0.0),
            notes=request.form.get('notes')
        )
        db.session.add(assignment)
        db.session.commit()
        flash('Assignment created')
        return redirect(url_for('assignments'))
    employees = Employee.query.filter_by(active=True).all()
    clients = Client.query.filter_by(active=True).all()
    assignments = Assignment.query.filter_by(active=True).all()
    return render_template('assignments.html', employees=employees, clients=clients, assignments=assignments)

@app.route('/clock', methods=['GET', 'POST'])
def clock():
    if request.method == 'POST':
        pin = request.form['pin']
        action = request.form['action']
        client_id = request.form.get('client_id')
        caller_id = request.form.get('caller_id', '')
        employee = Employee.query.filter_by(pin=pin, active=True).first()
        if not employee:
            flash('Invalid PIN', 'error')
            return redirect(url_for('clock'))
        if action == 'in':
            if not client_id:
                flash('Client required', 'error')
                return redirect(url_for('clock'))
            client = Client.query.get(client_id)
            location_verified = False
            if client and client.phone and caller_id:
                norm_caller = ''.join(filter(str.isdigit, caller_id))[-10:]
                norm_client = ''.join(filter(str.isdigit, client.phone))[-10:]
                location_verified = norm_caller == norm_client
            visit = Visit(
                employee_id=employee.id,
                client_id=client_id,
                clock_in=datetime.utcnow(),
                method='telephony',
                caller_id=caller_id,
                location_verified=location_verified,
                service_type=client.service_type if client else None
            )
            db.session.add(visit)
            db.session.commit()
            flash(f'{employee.name} clocked IN')
        else:
            open_visit = Visit.query.filter_by(employee_id=employee.id, clock_out=None).order_by(Visit.clock_in.desc()).first()
            if open_visit:
                open_visit.clock_out = datetime.utcnow()
                db.session.commit()
                flash(f'{employee.name} clocked OUT. Hours: {open_visit.hours}')
            else:
                flash('No open visit', 'error')
        return redirect(url_for('clock'))
    employees = Employee.query.filter_by(active=True).all()
    clients = Client.query.filter_by(active=True).all()
    return render_template('clock.html', employees=employees, clients=clients)

@app.route('/visits')
def visits():
    employee_id = request.args.get('employee_id', type=int)
    client_id = request.args.get('client_id', type=int)
    date_str = request.args.get('date')
    query = Visit.query
    if employee_id:
        query = query.filter_by(employee_id=employee_id)
    if client_id:
        query = query.filter_by(client_id=client_id)
    if date_str:
        try:
            day = datetime.strptime(date_str, '%Y-%m-%d')
            next_day = day + timedelta(days=1)
            query = query.filter(Visit.clock_in >= day, Visit.clock_in < next_day)
        except:
            pass
    visits = query.order_by(Visit.clock_in.desc()).limit(500).all()
    employees = Employee.query.filter_by(active=True).all()
    clients = Client.query.filter_by(active=True).all()
    return render_template('visits.html', visits=visits, employees=employees, clients=clients,
                           selected_employee=employee_id, selected_client=client_id, selected_date=date_str)

@app.route('/upload_manual', methods=['GET', 'POST'])
def upload_manual():
    if request.method == 'POST':
        employee_id = request.form['employee_id']
        file = request.files.get('sheet')
        notes = request.form.get('notes')
        week_start = request.form.get('week_start')
        if file and file.filename:
            filename = secure_filename(file.filename)
            filepath = os.path.join(app.config['UPLOAD_FOLDER'], filename)
            file.save(filepath)
            sheet = ManualSheet(
                employee_id=employee_id,
                filename=filename,
                notes=notes,
                overrides_week_start=datetime.strptime(week_start, '%Y-%m-%d').date() if week_start else None
            )
            db.session.add(sheet)
            db.session.commit()
            flash('Manual sheet uploaded. You can use this to override digital hours for that week.')
            return redirect(url_for('upload_manual'))
    employees = Employee.query.filter_by(active=True).all()
    sheets = ManualSheet.query.order_by(ManualSheet.uploaded_at.desc()).all()
    return render_template('upload_manual.html', employees=employees, sheets=sheets)

@app.route('/payroll')
def payroll():
    start, end = get_week_range()
    employees = Employee.query.filter_by(active=True).all()
    payroll_data = []
    total_pay = 0
    for emp in employees:
        hours = calculate_employee_hours(emp.id, start, end)
        pay = round(hours * emp.hourly_rate, 2)
        total_pay += pay
        # Check existing payment
        payment = Payment.query.filter_by(employee_id=emp.id, week_start=start.date()).first()
        payroll_data.append({
            'id': emp.id,
            'name': emp.name,
            'hours': round(hours, 2),
            'rate': emp.hourly_rate,
            'pay': pay,
            'expected': emp.expected_weekly_hours,
            'bank': emp.bank_name or 'Not set',
            'payment': payment
        })
    return render_template('payroll.html', payroll_data=payroll_data, total_pay=round(total_pay, 2),
                           week_start=start.strftime('%Y-%m-%d'), week_end=(end-timedelta(days=1)).strftime('%Y-%m-%d'))

@app.route('/record_payment', methods=['POST'])
def record_payment():
    employee_id = request.form['employee_id']
    week_start = datetime.strptime(request.form['week_start'], '%Y-%m-%d').date()
    hours = safe_float(request.form.get('hours'), 0.0)
    gross = safe_float(request.form.get('gross'), 0.0)
    eft = request.form.get('eft_number')
    sent = request.form.get('sent_date')
    payment = Payment(
        employee_id=employee_id,
        week_start=week_start,
        hours=hours,
        gross_pay=gross,
        eft_number=eft,
        sent_date=datetime.strptime(sent, '%Y-%m-%d') if sent else None,
        status='Sent' if sent else 'Pending'
    )
    db.session.add(payment)
    db.session.commit()
    flash('Payment / EFT recorded')
    return redirect(url_for('payroll'))

@app.route('/export/clean_payroll')
def export_clean_payroll():
    """Clean weekly hours export for uploading to Gusto, ADP, Paychex, etc."""
    start, end = get_week_range()
    employees = Employee.query.filter_by(active=True).all()
    output = io.StringIO()
    writer = csv.writer(output)
    # Simple, widely accepted format
    writer.writerow([
        'Employee Name',
        'Employee ID',
        'Regular Hours',
        'Overtime Hours',
        'Hourly Rate',
        'Gross Pay',
        'Week Start',
        'Week End'
    ])
    for emp in employees:
        hours = calculate_employee_hours(emp.id, start, end)
        regular = min(hours, 40.0)
        overtime = max(0.0, hours - 40.0)
        # Simple OT at 1.5x for the overtime portion
        regular_pay = round(regular * emp.hourly_rate, 2)
        ot_pay = round(overtime * emp.hourly_rate * 1.5, 2)
        gross = round(regular_pay + ot_pay, 2)
        writer.writerow([
            emp.name,
            emp.id,
            round(regular, 2),
            round(overtime, 2),
            emp.hourly_rate,
            gross,
            start.strftime('%Y-%m-%d'),
            (end - timedelta(days=1)).strftime('%Y-%m-%d')
        ])
    output.seek(0)
    filename = f'clean_payroll_{start.strftime("%Y%m%d")}.csv'
    return send_file(
        io.BytesIO(output.getvalue().encode()),
        mimetype='text/csv',
        as_attachment=True,
        download_name=filename
    )

    start, end = get_week_range()
    employees = Employee.query.filter_by(active=True).all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(['Employee', 'Hours', 'Rate', 'Gross Pay', 'Expected', 'Bank', 'EFT', 'Sent Date', 'Status'])
    for emp in employees:
        hours = calculate_employee_hours(emp.id, start, end)
        pay = round(hours * emp.hourly_rate, 2)
        payment = Payment.query.filter_by(employee_id=emp.id, week_start=start.date()).first()
        writer.writerow([
            emp.name, hours, emp.hourly_rate, pay, emp.expected_weekly_hours,
            emp.bank_name or '', payment.eft_number if payment else '',
            payment.sent_date.strftime('%Y-%m-%d') if payment and payment.sent_date else '',
            payment.status if payment else 'Not recorded'
        ])
    output.seek(0)
    return send_file(io.BytesIO(output.getvalue().encode()), mimetype='text/csv',
                     as_attachment=True, download_name=f'payroll_{start.strftime("%Y%m%d")}.csv')

# API clock endpoint (for real telephony later)
@app.route('/api/clock', methods=['POST'])
def api_clock():
    data = request.json or request.form
    pin = data.get('pin')
    action = data.get('action')
    caller_id = data.get('From') or data.get('caller_id')
    employee = Employee.query.filter_by(pin=pin, active=True).first()
    if not employee:
        return jsonify({'status': 'error', 'message': 'Invalid PIN'}), 400
    if action == 'in':
        client_id = data.get('client_id')
        if not client_id:
            return jsonify({'status': 'error', 'message': 'Client required'}), 400
        client = Client.query.get(client_id)
        location_verified = False
        if client and client.phone and caller_id:
            norm_caller = ''.join(filter(str.isdigit, str(caller_id)))[-10:]
            norm_client = ''.join(filter(str.isdigit, client.phone))[-10:]
            location_verified = norm_caller == norm_client
        visit = Visit(
            employee_id=employee.id,
            client_id=client_id,
            clock_in=datetime.utcnow(),
            method='telephony',
            caller_id=caller_id,
            location_verified=location_verified,
            service_type=client.service_type if client else None
        )
        db.session.add(visit)
        db.session.commit()
        return jsonify({'status': 'ok', 'visit_id': visit.id})
    else:
        open_visit = Visit.query.filter_by(employee_id=employee.id, clock_out=None).order_by(Visit.clock_in.desc()).first()
        if not open_visit:
            return jsonify({'status': 'error', 'message': 'No open visit'}), 400
        open_visit.clock_out = datetime.utcnow()
        db.session.commit()
        return jsonify({'status': 'ok', 'hours': open_visit.hours})

with app.app_context():
    db.create_all()

if __name__ == '__main__':
    port = int(os.environ.get('PORT', 5001))
    app.run(debug=True, host='0.0.0.0', port=port)

