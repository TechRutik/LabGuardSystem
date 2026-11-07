# LabGuard AI

**A computer laboratory monitoring and alerting project**

LabGuard AI combines two camera-monitoring workflows, PC heartbeat reporting, and a web dashboard. It helps laboratory staff review configured detections and device status in one place. The system is a student project and monitoring aid; detections need human review before anyone acts on them.

![LabGuard AI dashboard preview](assets/screenshots/01-dashboard-overview.png)

## What it does

- **Face monitoring (CAM01):** SCRFD locates faces, then ArcFace through UniFace compares them with enrolled users. Candidate events and snapshots can be reviewed in the dashboard.
- **Movement evidence:** CAM01 estimates an image region below each face track and checks for visible movement. It can save a short GIF clip when movement is detected; this is a motion estimate, not full body-pose recognition.
- **Restricted-object monitoring (CAM02):** YOLO11n and a custom snack model check for configured categories such as bags, bottles, and food. Region, confidence, and timing rules control which detections become events.
- **PC status:** The heartbeat service receives updates from monitored computers and reports their latest status and last-seen time. A PC monitoring client must be configured to send those updates.
- **Alerts and announcements:** Qualifying events can trigger Telegram messages and configured spoken alerts. Administrators can also send lab announcements from the dashboard.
- **Event review:** MongoDB stores user, camera, and event records. Event snapshots are saved as files and linked to their records for dashboard review.

## System flow

```mermaid
flowchart LR
    C1[CAM01 face stream] --> F[SCRFD detection and ArcFace comparison]
    C2[CAM02 object stream] --> O[YOLO11n and custom snack model]
    F --> E[Event records]
    O --> E
    E --> DB[(MongoDB)]
    E --> S[Snapshot files]
    DB --> W[Flask web dashboard]
    S --> W
    P[PC monitoring clients] --> H[Heartbeat service]
    H --> W
    E --> N[Optional Telegram and voice alerts]
    W --> R[Administrator review]
```

## Technology

- Python, Flask, and HTML/CSS/JavaScript
- MongoDB and PyMongo
- OpenCV
- SCRFD and ArcFace through UniFace
- YOLO11n with a project-specific object model
- Telegram Bot API
- Piper voice synthesis, with optional ElevenLabs integration

## Run locally

### Prerequisites

- Python and pip
- A reachable MongoDB database
- Camera streams reachable from the machine running LabGuard AI
- Optional Telegram credentials for Telegram alerts

### Setup

1. Create and activate a virtual environment:

   ```bash
   python -m venv .venv
   ```

   Windows PowerShell:

   ```powershell
   .venv\Scripts\Activate.ps1
   ```

   macOS or Linux:

   ```bash
   source .venv/bin/activate
   ```

2. Install dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Create a local environment file:

   ```powershell
   Copy-Item .env.example .env
   ```

   On macOS or Linux, use `cp .env.example .env`.

4. Set `MONGODB_URI` in `.env`. Add Telegram or ElevenLabs credentials only if you plan to use those services.
5. Start LabGuard AI:

   ```bash
   python run.py
   ```

6. Open [http://127.0.0.1:5000](http://127.0.0.1:5000) and configure the CAM01 and CAM02 camera IP addresses on the Settings page.

The launcher starts the camera services, PC heartbeat server, and Flask dashboard. Camera services wait for camera configuration and a reachable stream. The dashboard uses `http://127.0.0.1:5001` for the local PC heartbeat server by default.

## Configuration

| Variable | Purpose |
| --- | --- |
| `MONGODB_URI` | MongoDB connection string; required |
| `MONGODB_DATABASE` | Database name; defaults to `labguard` in `.env.example` |
| `MONGODB_COLLECTION` | Authorized-user collection name; defaults to `registered_users` in `.env.example` |
| `LABGUARD_BOT_TOKEN` | Telegram bot token; optional |
| `LABGUARD_CHAT_ID` | Telegram destination chat; optional |
| `ELEVENLABS_API_KEY` | Enables the optional ElevenLabs voice provider |
| `ELEVENLABS_VOICE_ID` | Optional ElevenLabs voice selection |
| `ELEVENLABS_MODEL_ID` | Optional ElevenLabs model selection |

Keep `.env` private. Do not commit database credentials, bot tokens, API keys, or private camera addresses.

## Screenshots

Click an image to view it at full size.

<table>
  <tr>
    <td><a href="assets/screenshots/01-dashboard-overview.png"><img src="assets/screenshots/01-dashboard-overview.png" alt="LabGuard AI dashboard overview" width="480"></a><br>Dashboard overview</td>
    <td><a href="assets/screenshots/02-user-management.png"><img src="assets/screenshots/02-user-management.png" alt="Authorized user management and enrollment" width="480"></a><br>User management</td>
  </tr>
  <tr>
    <td><a href="assets/screenshots/03-pc-monitoring.png"><img src="assets/screenshots/03-pc-monitoring.png" alt="PC monitoring dashboard" width="480"></a><br>PC monitoring</td>
    <td><a href="assets/screenshots/04-telegram-pc-alerts.png"><img src="assets/screenshots/04-telegram-pc-alerts.png" alt="Telegram PC monitoring alerts" width="480"></a><br>Telegram PC alerts</td>
  </tr>
  <tr>
    <td><a href="assets/screenshots/05-face-recognition-demo.png"><img src="assets/screenshots/05-face-recognition-demo.png" alt="Face recognition demo" width="480"></a><br>Face recognition demo</td>
    <td><a href="assets/screenshots/06-unauthorized-entry-alerts.png"><img src="assets/screenshots/06-unauthorized-entry-alerts.png" alt="Unauthorized entry alert dashboard" width="480"></a><br>Unauthorized entry alerts</td>
  </tr>
  <tr>
    <td><a href="assets/screenshots/07-restricted-object-demo.png"><img src="assets/screenshots/07-restricted-object-demo.png" alt="Restricted object detection demo" width="480"></a><br>Restricted object demo</td>
    <td><a href="assets/screenshots/08-restricted-object-alerts.png"><img src="assets/screenshots/08-restricted-object-alerts.png" alt="Restricted object alert dashboard" width="480"></a><br>Restricted object alerts</td>
  </tr>
  <tr>
    <td><a href="assets/screenshots/09-telegram-object-alerts.png"><img src="assets/screenshots/09-telegram-object-alerts.png" alt="Telegram object detection alerts" width="480"></a><br>Telegram object alerts</td>
    <td><a href="assets/screenshots/10-announcements.png"><img src="assets/screenshots/10-announcements.png" alt="Lab announcement interface" width="480"></a><br>Announcements</td>
  </tr>
</table>

## Limitations and responsible use

Detection quality depends on camera placement, lighting, image quality, network connectivity, and model thresholds. Computer status can become stale if a client stops sending heartbeat messages. Face embeddings and event images are sensitive data; limit access and retention, and review detections in context before taking action.

## Project team

Suraj Deshmukh, Sahil Bhele, Rutik Ingle, Darshan Mirge, and Kunal Rathod  
Government Polytechnic, Amravati  
Project guide: Prof. G. R. Savant
