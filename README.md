# Home Health Payroll & EVV System
**Ready for Render deployment**

## Deploy to Render (permanent free link)

### Step 1: Upload to GitHub
1. Go to [github.com](https://github.com) and create a free account
2. Click **New repository**
3. Name it `home-health-payroll` (or anything)
4. Click **Create repository**
5. Click **uploading an existing file**
6. Drag and drop **all the files** from this folder into the upload area
7. Click **Commit changes**

### Step 2: Deploy on Render
1. Go to [render.com](https://render.com) and sign up (free)
2. Click **New +** → **Web Service**
3. Connect your GitHub account and pick the repository you just made
4. Render will auto-detect the settings. Confirm:
   - **Build Command**: `pip install -r requirements.txt`
   - **Start Command**: `gunicorn app:app`
5. Click **Create Web Service**

Wait 2–3 minutes. When it finishes, Render gives you a permanent link like:
`https://home-health-payroll.onrender.com`

That link is what you send to people.

### Notes
- Free tier may sleep after inactivity (first load takes ~30 seconds)
- Database resets on free tier restarts (fine for demos)
- To run locally instead: `python3 app.py` then open http://localhost:5001

