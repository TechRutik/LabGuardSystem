from flask import Flask, request, jsonify, render_template_string

import os
import socket
import threading
import time
import requests
from dotenv import load_dotenv
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env")


# =========================================================
# FLASK
# =========================================================

app = Flask(__name__)


# =========================================================
# SETTINGS
# =========================================================

HOST = "0.0.0.0"
PORT = 5001

INACTIVE_TIME = 240       # 4 minutes
SLEEP_TIME = 300          # 5 minutes
OFFLINE_TIMEOUT = 30      # heartbeat missing
CHECK_INTERVAL = 5


# =========================================================
# TELEGRAM
# =========================================================

BOT_TOKEN = os.getenv("LABGUARD_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("LABGUARD_CHAT_ID", "").strip()


# =========================================================
# PC DATA
# =========================================================

pc_status = {}

lock = threading.Lock()


# =========================================================
# TELEGRAM FUNCTION
# =========================================================

def send_telegram(message):

    try:

        if not BOT_TOKEN or not CHAT_ID:

            print(
                "Telegram not configured: set "
                "LABGUARD_BOT_TOKEN and LABGUARD_CHAT_ID in .env"
            )

            return False

        url = (
            f"https://api.telegram.org/"
            f"bot{BOT_TOKEN}/sendMessage"
        )

        data = {
            "chat_id": CHAT_ID,
            "text": message
        }

        response = requests.post(
            url,
            data=data,
            timeout=10
        )

        if response.status_code == 200:

            print("Telegram alert sent")
            return True

        print(
            "Telegram error:",
            response.text
        )

        return False

    except Exception as e:

        print(
            "Telegram connection error:",
            e
        )

        return False


def get_server_ip():

    try:

        with socket.socket(
            socket.AF_INET,
            socket.SOCK_DGRAM
        ) as probe:

            probe.connect(("8.8.8.8", 80))
            local_ip = probe.getsockname()[0]

            if local_ip and not local_ip.startswith("127."):
                return local_ip

    except OSError:

        pass


    try:

        addresses = socket.getaddrinfo(
            socket.gethostname(),
            None,
            socket.AF_INET
        )

        for address in addresses:

            local_ip = address[4][0]

            if (
                local_ip
                and not local_ip.startswith("127.")
                and not local_ip.startswith("169.254.")
            ):
                return local_ip

    except OSError:

        pass

    return "127.0.0.1"


# =========================================================
# HEARTBEAT
# =========================================================

@app.route(
    "/heartbeat",
    methods=["POST"]
)
def heartbeat():

    try:

        data = request.get_json(
            silent=True
        )

        if not data:

            return jsonify({
                "success": False,
                "message": "No JSON received"
            }), 400


        pc_name = data.get(
            "pc_name",
            "UNKNOWN"
        )

        idle_seconds = float(
            data.get(
                "idle_seconds",
                0
            )
        )


        content_active = bool(
            data.get(
                "content_active",
                data.get(
                    "foreground_active",
                    False
                )
            )
        )


        power_state = data.get(
            "power_state",
            "AWAKE"
        )


        event = data.get(
            "event",
            "HEARTBEAT"
        )


        now = time.time()


        # =================================================
        # SAVE HEARTBEAT DATA
        # =================================================

        with lock:

            old_data = pc_status.get(
                pc_name
            )


            # Preserve previous states
            inactive_alert_sent = (
                old_data.get(
                    "inactive_alert_sent",
                    False
                )
                if old_data
                else False
            )


            sleep_alert_sent = (
                old_data.get(
                    "sleep_alert_sent",
                    False
                )
                if old_data
                else False
            )


            pc_status[pc_name] = {

                "last_seen":
                    now,

                "idle_seconds":
                    idle_seconds,

                "content_active":
                    content_active,

                "power_state":
                    power_state,

                "event":
                    event,

                "status":
                    "ONLINE",

                "inactive_alert_sent":
                    inactive_alert_sent,

                "sleep_alert_sent":
                    sleep_alert_sent
            }


        # =================================================
        # SERVER TERMINAL
        # =================================================

        print(
            f"[HEARTBEAT] "
            f"{pc_name} | "
            f"Idle={round(idle_seconds)}s | "
            f"Content={content_active} | "
            f"Power={power_state}"
        )


        # =================================================
        # IMPORTANT
        #
        # NO TELEGRAM MESSAGE FOR:
        # ON
        # OFF
        # HEARTBEAT
        # RESUME
        # =================================================


        # =================================================
        # EXPLICIT SLEEP EVENT
        # =================================================

        if event == "SLEEP":

            with lock:

                if pc_name in pc_status:

                    pc_status[pc_name][
                        "status"
                    ] = "SLEEP"

                    pc_status[pc_name][
                        "power_state"
                    ] = "SLEEP"


            # Send ONLY sleep message
            # if not already sent

            if not sleep_alert_sent:

                send_telegram(
                    f"😴 {pc_name}\n\n"
                    f"PC went to sleep.\n"
                    f"Please shut down the PC."
                )

                with lock:

                    if pc_name in pc_status:

                        pc_status[pc_name][
                            "sleep_alert_sent"
                        ] = True


        else:

            # Normal heartbeat means PC is active/awake

            with lock:

                if pc_name in pc_status:

                    pc_status[pc_name][
                        "status"
                    ] = "ONLINE"

                    pc_status[pc_name][
                        "power_state"
                    ] = "AWAKE"


                    # If user starts using PC again,
                    # reset inactive warning.

                    if idle_seconds < INACTIVE_TIME:

                        pc_status[pc_name][
                            "inactive_alert_sent"
                        ] = False


                    # Reset sleep alert after resume/use

                    pc_status[pc_name][
                        "sleep_alert_sent"
                    ] = False


        return jsonify({
            "success": True,
            "message": "Heartbeat received"
        })


    except Exception as e:

        print(
            "❌ HEARTBEAT ERROR:",
            e
        )

        return jsonify({
            "success": False,
            "error": str(e)
        }), 500


# =========================================================
# MONITOR PCs
# =========================================================

def monitor_pcs():

    while True:

        time.sleep(
            CHECK_INTERVAL
        )


        now = time.time()


        with lock:

            pcs = list(
                pc_status.items()
            )


        for pc_name, data in pcs:

            last_seen = data.get(
                "last_seen",
                0
            )


            elapsed = (
                now -
                last_seen
            )


            idle_seconds = data.get(
                "idle_seconds",
                0
            )


            content_active = data.get(
                "content_active",
                False
            )


            status = data.get(
                "status",
                "ONLINE"
            )


            power_state = data.get(
                "power_state",
                "AWAKE"
            )


            inactive_alert_sent = data.get(
                "inactive_alert_sent",
                False
            )


            sleep_alert_sent = data.get(
                "sleep_alert_sent",
                False
            )


            # =================================================
            # 4 MINUTE NO INTERACTION
            # =================================================

            if (
                idle_seconds >= INACTIVE_TIME
                and not content_active
                and status == "ONLINE"
                and not inactive_alert_sent
            ):

                send_telegram(
                    f"⚠️ {pc_name}\n\n"
                    f"No keyboard/mouse interaction "
                    f"for 4 minutes.\n\n"
                    f"Please shut down the PC."
                )


                with lock:

                    if pc_name in pc_status:

                        pc_status[pc_name][
                            "inactive_alert_sent"
                        ] = True


            # =================================================
            # USER STARTED USING PC AGAIN
            # =================================================

            if idle_seconds < INACTIVE_TIME:

                with lock:

                    if pc_name in pc_status:

                        pc_status[pc_name][
                            "inactive_alert_sent"
                        ] = False


            # =================================================
            # VIDEO / PDF / CONTENT ACTIVE
            # =================================================

            if content_active:

                with lock:

                    if pc_name in pc_status:

                        pc_status[pc_name][
                            "inactive_alert_sent"
                        ] = False


            # =================================================
            # HEARTBEAT LOST
            # =================================================

            if elapsed > OFFLINE_TIMEOUT:

                # ---------------------------------------------
                # If agent explicitly reported SLEEP
                # ---------------------------------------------

                if power_state == "SLEEP":

                    if not sleep_alert_sent:

                        send_telegram(
                            f"😴 {pc_name}\n\n"
                            f"PC went to sleep.\n"
                            f"Please shut down the PC."
                        )


                        with lock:

                            if pc_name in pc_status:

                                pc_status[pc_name][
                                    "status"
                                ] = "SLEEP"

                                pc_status[pc_name][
                                    "power_state"
                                ] = "SLEEP"

                                pc_status[pc_name][
                                    "sleep_alert_sent"
                                ] = True

                    continue


                # ---------------------------------------------
                # Estimate idle time
                # ---------------------------------------------

                estimated_idle = (
                    idle_seconds +
                    elapsed
                )


                # ---------------------------------------------
                # 5 MINUTES IDLE → SLEEP
                #
                # IMPORTANT:
                # This sends ONLY SLEEP message.
                # It does NOT send OFF message.
                # ---------------------------------------------

                if (
                    estimated_idle >= SLEEP_TIME
                    and not content_active
                ):

                    if not sleep_alert_sent:

                        send_telegram(
                            f"😴 {pc_name}\n\n"
                            f"PC went to sleep.\n"
                            f"Please shut down the PC."
                        )


                        with lock:

                            if pc_name in pc_status:

                                pc_status[pc_name][
                                    "status"
                                ] = "SLEEP"

                                pc_status[pc_name][
                                    "power_state"
                                ] = "SLEEP"

                                pc_status[pc_name][
                                    "sleep_alert_sent"
                                ] = True


                # ---------------------------------------------
                # OTHERWISE
                #
                # NO TELEGRAM OFF MESSAGE
                #
                # Dashboard can still show OFFLINE.
                # ---------------------------------------------

                else:

                    with lock:

                        if pc_name in pc_status:

                            pc_status[pc_name][
                                "status"
                            ] = "OFFLINE"

                            pc_status[pc_name][
                                "power_state"
                            ] = "OFFLINE"


# =========================================================
# STATUS API
# =========================================================

@app.route(
    "/status",
    methods=["GET"]
)
def status():

    with lock:

        result = {}


        for pc_name, data in pc_status.items():

            result[pc_name] = {

                "status":
                    data.get(
                        "status",
                        "OFFLINE"
                    ),

                "last_seen":
                    data.get(
                        "last_seen",
                        0
                    ),

                "idle_seconds":
                    data.get(
                        "idle_seconds",
                        0
                    ),

                "content_active":
                    data.get(
                        "content_active",
                        False
                    ),

                "power_state":
                    data.get(
                        "power_state",
                        "AWAKE"
                    )
            }


        return jsonify(result)


@app.route("/heartbeat-info", methods=["GET"])
def heartbeat_info():
    global server_ip, heartbeat_url

    # Resolve the address on every request so the dashboard follows Wi-Fi
    # changes while the monitoring service remains running.
    current_ip = get_server_ip()
    if current_ip and not current_ip.startswith("127."):
        server_ip = current_ip
        heartbeat_url = f"http://{server_ip}:{PORT}/heartbeat"

    return jsonify({
        "server_ip": server_ip,
        "heartbeat_url": heartbeat_url
    })


# =========================================================
# DASHBOARD
# =========================================================

@app.route("/dashboard")
def dashboard():

    html = """

    <!DOCTYPE html>

    <html>

    <head>

        <title>PC Live Monitoring</title>

        <meta
            http-equiv="refresh"
            content="5"
        >

        <style>

            body {
                background:#101827;
                color:white;
                font-family:Arial;
                padding:30px;
            }

            h1 {
                text-align:center;
            }

            .pc {
                padding:20px;
                margin:20px;
                border-radius:12px;
                background:#1e293b;
            }

            .online {
                background:#15803d;
            }

            .offline {
                background:#b91c1c;
            }

            .sleep {
                background:#ca8a04;
            }

        </style>

    </head>

    <body>

        <h1>🖥️ PC Live Monitoring</h1>

        """

    with lock:

        for pc_name, data in pc_status.items():

            status = data.get(
                "status",
                "OFFLINE"
            )


            if status == "ONLINE":

                css = "online"

                text = "🟢 PC ON"


            elif status == "SLEEP":

                css = "sleep"

                text = "😴 PC SLEEP"


            else:

                css = "offline"

                text = "🔴 PC OFF"


            html += f"""

            <div class="pc {css}">

                <h2>{pc_name}</h2>

                <h3>{text}</h3>

                <p>
                    Idle:
                    {round(data.get(
                        "idle_seconds",
                        0
                    ))} seconds
                </p>

                <p>
                    Content:
                    {data.get(
                        "content_active",
                        False
                    )}
                </p>

            </div>

            """


    html += """

    </body>

    </html>

    """


    return render_template_string(
        html
    )


# =========================================================
# START SERVER
# =========================================================

print()
print("======================================")
print("          PC MONITOR SERVER")
print("======================================")

print("Server starting...")
print(f"Port        : {PORT}")
print(f"Heartbeat   : /heartbeat")
print(f"Status      : /status")
print(f"Dashboard   : /dashboard")
print(f"Inactive    : {INACTIVE_TIME} seconds")
print(f"Sleep       : {SLEEP_TIME} seconds")
print(f"Offline     : {OFFLINE_TIMEOUT} seconds")
print("======================================")


# =========================================================
# MONITOR THREAD
# =========================================================

threading.Thread(
    target=monitor_pcs,
    daemon=True
).start()


# =========================================================
# TELEGRAM SERVER ADDRESS
# =========================================================

server_ip = get_server_ip()
heartbeat_url = f"http://{server_ip}:{PORT}/heartbeat"

print(f"Server IP   : {server_ip}")
print(f"Agent URL   : {heartbeat_url}")

startup_message = (
    "LabGuard PC Monitoring Server Started\n\n"
    f"Server IP: {server_ip}\n"
    f"Port: {PORT}\n"
    f"Heartbeat URL: {heartbeat_url}"
)

threading.Thread(
    target=send_telegram,
    args=(startup_message,),
    daemon=True
).start()


# =========================================================
# FLASK
# =========================================================

app.run(
    host=HOST,
    port=PORT,
    debug=False
)
