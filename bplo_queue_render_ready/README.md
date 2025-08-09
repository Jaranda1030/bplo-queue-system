# BPLO Queue Prototype — Render-ready
Features:
- Priority toggle on ticket creation
- On Hold with reason (visible to client) + Resume
- QR tracking page with timeline
- Staff dashboard and public display

## Deploy on Render
Build command:
  pip install -r requirements.txt
Start command:
  gunicorn app:app --bind 0.0.0.0:$PORT

Env vars:
  ADMIN_PASSWORD=YourStrongPass
(Optional) WORKFLOW, PREFIX

Routes:
  /kiosk  /staff  /display  /track/<tracking>  /admin
