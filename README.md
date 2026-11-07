# LabGuard AI

**Intelligent lab security and monitoring**

LabGuard AI is a web-based project that brings laboratory camera events and computer status into one dashboard. It is designed to help staff review activity and alerts; detections should be checked by a responsible person.

![LabGuard AI dashboard preview](assets/screenshots/01-dashboard-overview.png)


## Screenshots

Click any image to view it at full size.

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
## Features

- Dashboard for camera status, events, announcements, and monitored PCs
- Face detection and comparison with enrolled users
- Configurable restricted-object detection, including bags, bottles, and food
- PC status reporting through client heartbeat messages
- Event records and snapshots for later review
- Optional Telegram and voice notifications when configured

## How it works

LabGuard AI combines a Flask web application with separate camera-monitoring and PC-monitoring services. Camera events and application data are stored in MongoDB, while event snapshots are saved as image files. The dashboard brings the available status and event information together for review.

## Technology

- Python and Flask
- MongoDB and PyMongo
- OpenCV
- SCRFD and ArcFace through UniFace for face detection and comparison
- YOLO11 and a custom model for configured object categories
- Telegram Bot API and optional voice notifications

## Run locally

1. Create and activate a Python virtual environment.
2. Install the project dependencies:

   ```bash
   pip install -r requirements.txt
   ```

3. Copy `.env.example` to `.env` and add the connection details and credentials for the services you plan to use.
4. Configure the camera streams and MongoDB connection for your environment.
5. Start the services:

   ```bash
   python run.py
   ```

Camera feeds and external notifications require valid local configuration. Keep `.env` private and never commit real credentials, bot tokens, or API keys.

## Limitations

Detection can be affected by lighting, camera placement, image quality, and network availability. PC status depends on clients continuing to send heartbeat messages. Evaluate the system in the intended environment and have staff review detections before acting on them.

## Project team

Suraj Deshmukh, Sahil Bhele, Rutik Ingle, Darshan Mirge, and Kunal Rathod  
Government Polytechnic, Amravati  
Project guide: Prof. G. R. Savant

