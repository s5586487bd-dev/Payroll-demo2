from app import app, db, Employee, Client, Assignment

def seed():
    with app.app_context():
        db.create_all()
        if Employee.query.count() > 0:
            print("Already has data.")
            return
        employees = [
            Employee(name="Maria Garcia", pin="1234", email="maria@example.com", phone="215-555-0101",
                     hourly_rate=16.50, expected_weekly_hours=35, bank_name="Chase", routing_number="021000021", account_number="****1234"),
            Employee(name="James Wilson", pin="5678", email="james@example.com", phone="215-555-0102",
                     hourly_rate=15.75, expected_weekly_hours=40, bank_name="PNC", routing_number="043000096", account_number="****5678"),
            Employee(name="Aisha Johnson", pin="9012", email="aisha@example.com", phone="215-555-0103",
                     hourly_rate=17.00, expected_weekly_hours=30, bank_name="Wells Fargo", routing_number="121000248", account_number="****9012"),
        ]
        for e in employees:
            db.session.add(e)
        clients = [
            Client(name="Eleanor Thompson", phone="215-555-2001", address="123 Oak St, Ambler PA",
                   medicaid_id="1234567890", service_type="Personal Care", is_evv_required=True),
            Client(name="Robert Chen", phone="215-555-2002", address="456 Maple Ave, Ambler PA",
                   service_type="Companion", is_evv_required=False),
            Client(name="Dorothy Williams", phone="215-555-2003", address="789 Pine Rd, Ambler PA",
                   medicaid_id="0987654321", service_type="Home Health Aide", is_evv_required=True),
        ]
        for c in clients:
            db.session.add(c)
        db.session.commit()
        assignments = [
            Assignment(employee_id=1, client_id=1, expected_hours_per_week=20),
            Assignment(employee_id=2, client_id=2, expected_hours_per_week=15),
            Assignment(employee_id=3, client_id=3, expected_hours_per_week=25),
            Assignment(employee_id=1, client_id=3, expected_hours_per_week=10),
        ]
        for a in assignments:
            db.session.add(a)
        db.session.commit()
        print("Sample data seeded. PINs: 1234, 5678, 9012")

if __name__ == '__main__':
    seed()
