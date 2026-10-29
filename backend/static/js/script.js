

/* =========================================================
   NAVIGATION
========================================================= */

const THEME_STORAGE_KEY = "labguard-theme";
let pcRecords = [];
let pcDataLoaded = false;
let pcSettingsTotal = null;
let pcRequestActive = false;
let pcRefreshTimer = null;
let pcToastTimer = null;
let announcementPollTimer = null;
let dashboardPeopleRefreshTimer = null;
let dashboardPeopleRequestActive = false;
let dashboardSummaryRequestActive = false;
let authorizedUsersRequestActive = false;
let liveDataRefreshTimer = null;
const alertEventRequestsActive = {
    unauthorized: false,
    restricted: false
};
let authorizedUsers = [];
let notificationPollTimer = null;
let notificationPollActive = false;
let notificationUnreadCount = 0;
let notificationSourcesInitialized = new Set();
let knownNotificationIds = new Set();
let alertNotifications = [];
const MAX_ALERT_NOTIFICATIONS = 5;
const ALERT_NOTIFICATION_POLL_INTERVAL = 10000;
const USER_FACE_POSITIONS = [
    { name: "center", title: "LOOK STRAIGHT", instruction: "Keep your face centered and look directly at the camera." },
    { name: "left", title: "TURN LEFT", instruction: "Slowly turn your face to the LEFT." },
    { name: "right", title: "TURN RIGHT", instruction: "Slowly turn your face to the RIGHT." },
    { name: "up", title: "LOOK UP", instruction: "Slowly look UP." },
    { name: "down", title: "LOOK DOWN", instruction: "Slowly look DOWN." }
];
const USER_FACE_IMAGES_PER_POSITION = 5;
let userFaceEnrollmentStream = null;
let userFaceEnrollmentActive = false;
const alertEvents = {
    unauthorized: [],
    restricted: []
};

try {
    const storedTotal = Number(localStorage.getItem("labguard-total-pcs"));
    if (Number.isInteger(storedTotal) && storedTotal > 0) pcSettingsTotal = storedTotal;
} catch { }

function pcElement(id) {
    return document.getElementById(id);
}

function setTheme(theme, persist = false) {
    const isLight = theme === "light";
    const button = document.getElementById("themeToggle");
    document.body.dataset.theme = isLight ? "light" : "dark";
    button.setAttribute("aria-pressed", String(isLight));
    button.setAttribute("aria-label", `Switch to ${isLight ? "dark" : "light"} mode`);
    button.title = `Switch to ${isLight ? "dark" : "light"} mode`;

    if (persist) {
        try { localStorage.setItem(THEME_STORAGE_KEY, isLight ? "light" : "dark"); } catch { }
    }
}

function initializeTheme() {
    let theme = "dark";
    try {
        if (localStorage.getItem(THEME_STORAGE_KEY) === "light") theme = "light";
    } catch { }

    setTheme(theme);
    document.getElementById("themeToggle").addEventListener("click", () => {
        setTheme(document.body.dataset.theme === "dark" ? "light" : "dark", true);
    });
}

function initializeAdminName() {
    const dialog = document.getElementById("adminNameDialog");
    const input = document.getElementById("adminNameInput");
    const error = document.getElementById("adminNameError");
    const profileButton = document.getElementById("adminProfileButton");
    const profileMenu = document.getElementById("adminProfileMenu");
    const saveButton = document.getElementById("saveAdminNameButton");
    const applyName = name => {
        document.querySelectorAll(".admin-display-name").forEach(element => {
            element.textContent = name;
        });
    };

    fetch("/api/admin-profile", { cache: "no-store" })
        .then(response => {
            if (!response.ok) throw new Error("Could not load administrator profile.");
            return response.json();
        })
        .then(profile => {
            if (profile.name) applyName(profile.name);
        })
        .catch(error => console.error(error));

    profileButton.addEventListener("click", () => {
        profileMenu.hidden = !profileMenu.hidden;
        profileButton.setAttribute("aria-expanded", String(!profileMenu.hidden));
    });

    document.getElementById("openAdminNameDialog").addEventListener("click", () => {
        profileMenu.hidden = true;
        profileButton.setAttribute("aria-expanded", "false");
        input.value = document.getElementById("adminNameTopbar").textContent.trim();
        error.hidden = true;
        dialog.showModal();
        input.focus();
        input.select();
    });

    document.getElementById("cancelAdminNameButton").addEventListener("click", () => dialog.close());
    saveButton.addEventListener("click", async () => {
        const name = input.value.trim();
        if (!name) {
            error.textContent = "Enter an administrator name.";
            error.hidden = false;
            input.focus();
            return;
        }

        saveButton.disabled = true;
        try {
            const response = await fetch("/api/admin-profile", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ name })
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) {
                throw new Error(result.message || "Could not save the administrator name.");
            }

            applyName(name);
            dialog.close();
            pcToast("Administrator name updated.");
        } catch (saveError) {
            error.textContent = saveError.message || "Could not save the administrator name.";
            error.hidden = false;
        } finally {
            saveButton.disabled = false;
        }
    });

    document.addEventListener("click", event => {
        if (event.target.closest(".profile-menu-container")) return;
        profileMenu.hidden = true;
        profileButton.setAttribute("aria-expanded", "false");
    });

    document.addEventListener("keydown", event => {
        if (event.key !== "Escape") return;
        profileMenu.hidden = true;
        profileButton.setAttribute("aria-expanded", "false");
    });

    dialog.addEventListener("click", event => {
        if (event.target === dialog) dialog.close();
    });
}

function cameraSettingsIsValidIp(value) {
    const octets = value.trim().split(".");
    return octets.length === 4 && octets.every(octet =>
        /^\d{1,3}$/.test(octet) && Number(octet) <= 255
    );
}

function bindCameraSettings() {
    const form = document.getElementById("camera-settings-form");
    const status = document.getElementById("camera-settings-status");

    fetch("/api/cameras", { cache: "no-store" })
        .then(response => {
            if (!response.ok) throw new Error("Could not load saved camera settings.");
            return response.json();
        })
        .then(cameras => {
            const camera1 = cameras.find(camera => camera.camera_id === "CAM01");
            const camera2 = cameras.find(camera => camera.camera_id === "CAM02");
            document.getElementById("camera-1-ip").value = camera1?.ip || "";
            document.getElementById("camera-2-ip").value = camera2?.ip || "";
        })
        .catch(() => {
            status.textContent = "Could not load saved camera settings.";
            status.classList.add("is-error");
        });

    form.addEventListener("submit", async event => {
        event.preventDefault();
        status.classList.remove("is-error");

        const settings = {
            cam1Ip: document.getElementById("camera-1-ip").value.trim(),
            cam2Ip: document.getElementById("camera-2-ip").value.trim()
        };

        if (!cameraSettingsIsValidIp(settings.cam1Ip) || !cameraSettingsIsValidIp(settings.cam2Ip)) {
            status.textContent = "Enter a valid IPv4 address for both cameras.";
            status.classList.add("is-error");
            return;
        }

        try {
            const response = await fetch("/api/cameras", {
                method: "PUT",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify(settings)
            });
            const result = await response.json();
            if (!response.ok) throw new Error(result.message || "Unable to save camera settings.");
            status.textContent = result.message;
        } catch (error) {
            status.textContent = error.message || "Unable to save camera settings.";
            status.classList.add("is-error");
        }
    });
}

function statusOf(pc) {
    const state = String(pc.status || "").toUpperCase();
    return state === "SLEEP" || String(pc.power_state || "").toUpperCase() === "SLEEP"
        ? "Sleep Mode"
        : state === "ONLINE" ? "Online" : "Offline";
}

function pcStatusClass(status) {
    return status === "Sleep Mode" ? "sleep" : status.toLowerCase();
}

function pcTimestamp(value) {
    if (value === null || value === undefined || value === "") return 0;
    const numeric = Number(value);
    if (Number.isFinite(numeric)) return numeric < 1e12 ? numeric * 1000 : numeric;
    const parsed = Date.parse(value);
    return Number.isFinite(parsed) ? parsed : 0;
}

function pcTimeAgo(value) {
    const timestamp = pcTimestamp(value);
    if (!timestamp) return "Not reported";
    const seconds = Math.max(0, Math.floor((Date.now() - timestamp) / 1000));
    if (seconds < 60) return "Just now";
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
    if (seconds < 86400) return `${Math.floor(seconds / 3600)} hr ago`;
    if (seconds < 172800) return "Yesterday";
    return `${Math.floor(seconds / 86400)} days ago`;
}

function isTodayTimestamp(value) {
    const timestamp = new Date(value);
    const today = new Date();
    return !Number.isNaN(timestamp.getTime()) &&
        timestamp.getFullYear() === today.getFullYear() &&
        timestamp.getMonth() === today.getMonth() &&
        timestamp.getDate() === today.getDate();
}

function formatAlertTimestamp(value, includeSeconds = true) {
    const timestamp = new Date(value);
    const date = timestamp.toLocaleDateString("en-GB", {
        day: "2-digit",
        month: "2-digit",
        year: "numeric"
    });
    const timeOptions = {
        hour: "numeric",
        minute: "2-digit",
        hour12: true
    };
    if (includeSeconds) timeOptions.second = "2-digit";
    return `${date}, ${timestamp.toLocaleTimeString("en-US", timeOptions)}`;
}

function pcEscapeHtml(value) {
    return String(value ?? "").replace(/[&<>"']/g, character => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", "\"": "&quot;", "'": "&#39;"
    })[character]);
}

function pcToast(message, error = false) {
    let toast = pcElement("pcToast");
    if (!toast) {
        toast = document.createElement("div");
        toast.id = "pcToast";
        toast.className = "pc-toast";
        toast.setAttribute("role", "status");
        document.body.appendChild(toast);
    }
    toast.classList.toggle("error", error);
    toast.textContent = message;
    clearTimeout(pcToastTimer);
    pcToastTimer = setTimeout(() => toast.remove(), 3200);
}

function restrictedObjectAlertMessage(detections) {
    const labels = new Map([
        ["bag", "Bag"],
        ["bottle", "Bottle"],
        ["food", "Food"]
    ]);
    const categories = [...new Set((detections || []).map(item => {
        const rawCategory = typeof item === "string"
            ? item
            : item.category || item.class_name || item.name || item.class || "";
        const normalized = String(rawCategory).toLowerCase();
        if (normalized.includes("bottle")) return "bottle";
        if (normalized.includes("bag") || normalized.includes("backpack") || normalized.includes("suitcase")) return "bag";
        if (["food", "snack", "cake", "chips", "chocolate", "cracker", "wafer"].some(term => normalized.includes(term))) return "food";
        return "";
    }).filter(Boolean))];

    if (!categories.length) {
        return "Object";
    }

    return categories.map(category => labels.get(category)).join(", ");
}

function renderAlertNotifications() {
    const button = document.getElementById("notificationButton");
    const dot = document.getElementById("notificationDot");
    const list = document.getElementById("notificationList");
    const unreadCount = alertNotifications.filter(event => event.unread).length;

    dot.hidden = unreadCount === 0;
    dot.textContent = unreadCount > 9 ? "9+" : String(unreadCount);
    dot.classList.toggle("has-count", unreadCount > 0);
    button.setAttribute("aria-label", unreadCount ? `Notifications, ${unreadCount} unread` : "Notifications");
    document.getElementById("notificationSummary").textContent = unreadCount
        ? `${unreadCount} new ${unreadCount === 1 ? "alert" : "alerts"}`
        : "No new alerts";

    if (!alertNotifications.length) {
        list.innerHTML = '<p class="notification-empty">No recent alerts.</p>';
        return;
    }

    list.innerHTML = alertNotifications.map(event => {
        const unauthorized = event.kind === "unauthorized";
        const heading = unauthorized ? "Unauthorized entry" : "Lab rules alert";
        const detail = unauthorized
            ? `Similarity ${Number(event.similarity || 0).toFixed(2)}`
            : restrictedObjectAlertMessage(event.detections);
        const timestamp = formatAlertTimestamp(event.timestamp, false);
        const route = unauthorized ? "#/unauthorized-entry" : "#/restricted-object-alert";
        return `<button class="notification-item${event.unread ? " is-unread" : ""}" type="button" role="listitem" data-notification-route="${route}"><strong>${heading}</strong><span>${pcEscapeHtml(detail)}</span><time>${pcEscapeHtml(event.camera_id || "Camera")} · ${pcEscapeHtml(timestamp)}</time></button>`;
    }).join("");
}

async function pollAlertNotifications() {
    if (notificationPollActive) return;
    notificationPollActive = true;

    try {
        const sources = [
            ["unauthorized", "/api/alerts/unauthorized"],
            ["restricted", "/api/alerts/restricted-objects"]
        ];
        const results = await Promise.allSettled(
            sources.map(([, endpoint]) => getDashboardData(endpoint))
        );
        const previousUnread = new Set(
            alertNotifications.filter(event => event.unread).map(event => event.notificationId)
        );
        const currentEvents = [];
        let newAlertCount = 0;

        results.forEach((result, index) => {
            const [kind] = sources[index];
            if (result.status !== "fulfilled" || !Array.isArray(result.value)) {
                currentEvents.push(
                    ...alertNotifications.filter(event => event.kind === kind)
                );
                return;
            }

            const alreadyInitialized = notificationSourcesInitialized.has(kind);
            const previousEvents = alertEvents[kind];
            alertEvents[kind] = result.value;
            updateAlertEventSummary(kind, result.value);

            const route = window.location.hash.replace(/^#\/?/, "");
            const alertRoute = kind === "unauthorized"
                ? "unauthorized-entry"
                : "restricted-object-alert";
            if (route === alertRoute && alertRecordsChanged(previousEvents, result.value)) {
                renderAlertEvents(kind);
            }

            const dashboardCount = document.getElementById(
                kind === "unauthorized" ? "dashboardUnauthorizedCount" : "dashboardRestrictedCount"
            );
            dashboardCount.textContent = String(
                result.value.filter(event => isTodayTimestamp(event.timestamp)).length
            );

            result.value.forEach(event => {
                const notificationId = `${kind}:${event.id || event.timestamp}`;
                const isNew = alreadyInitialized && !knownNotificationIds.has(notificationId);
                if (isNew) newAlertCount++;
                currentEvents.push({
                    ...event,
                    kind,
                    notificationId,
                    unread: isNew || previousUnread.has(notificationId)
                });
            });

            notificationSourcesInitialized.add(kind);
        });

        currentEvents.sort((left, right) =>
            new Date(right.timestamp) - new Date(left.timestamp)
        );
        alertNotifications = currentEvents.slice(0, MAX_ALERT_NOTIFICATIONS);
        currentEvents.forEach(event => knownNotificationIds.add(event.notificationId));

        renderAlertNotifications();
        if (newAlertCount) {
            pcToast(newAlertCount === 1 ? "A new alert was received." : `${newAlertCount} new alerts were received.`);
        }
    } finally {
        notificationPollActive = false;
    }
}

function startAlertNotifications() {
    renderAlertNotifications();
    pollAlertNotifications();
    if (notificationPollTimer) return;

    notificationPollTimer = window.setInterval(() => {
        if (!document.hidden) pollAlertNotifications();
    }, ALERT_NOTIFICATION_POLL_INTERVAL);
}

function pcSetConnection(connected) {
    const status = pcElement("pcBackendStatus");
    status.classList.toggle("connected", connected);
    status.classList.toggle("unavailable", !connected);
    pcElement("pcBackendStatusText").textContent = connected
        ? "Server Connected"
        : "Server Disconnected";
}

function pcRenderStats() {
    pcElement("pcTotalValue").textContent = Number.isInteger(pcSettingsTotal)
        ? String(pcSettingsTotal) : "—";
    pcElement("pcOnlineValue").textContent = pcDataLoaded
        ? String(pcRecords.filter(pc => statusOf(pc) === "Online").length) : "—";
    pcElement("pcOfflineValue").textContent = pcDataLoaded
        ? String(pcRecords.filter(pc => statusOf(pc) === "Offline").length) : "—";
    pcElement("pcSleepValue").textContent = pcDataLoaded
        ? String(pcRecords.filter(pc => statusOf(pc) === "Sleep Mode").length) : "—";
}

function pcRenderCards() {
    const grid = pcElement("pcCardGrid");
    if (!pcDataLoaded) {
        grid.innerHTML = '<div class="pc-grid-message error">PC monitoring server is unavailable. No live PC status is being shown.</div>';
        return;
    }
    if (!pcRecords.length) {
        grid.innerHTML = '<div class="pc-grid-message">No PCs are currently reporting.</div>';
        return;
    }

    const query = pcElement("pcSearchInput").value.trim().toLowerCase();
    const filter = pcElement("pcStatusFilter").value;
    const sort = pcElement("pcSortFilter").value;
    const records = pcRecords.filter(pc => {
        const name = String(pc.name || "").toLowerCase();
        const id = String(pc.id || "").toLowerCase();
        return (name.includes(query) || id.includes(query)) &&
            (filter === "all" || statusOf(pc) === filter);
    });

    records.sort((a, b) => {
        if (sort === "name") return String(a.name || a.id || "").localeCompare(String(b.name || b.id || ""));
        if (sort === "status") return statusOf(a).localeCompare(statusOf(b));
        return sort === "last-seen"
            ? pcTimestamp(a.last_seen) - pcTimestamp(b.last_seen)
            : pcTimestamp(b.last_seen) - pcTimestamp(a.last_seen);
    });

    if (!records.length) {
        grid.innerHTML = '<div class="pc-grid-message">No PCs match these filters.</div>';
        return;
    }

    grid.innerHTML = records.map(pc => {
        const name = pc.name || pc.id || "Unknown PC";
        const status = statusOf(pc);
        return `<article class="pc-monitor-card">
            <div class="pc-monitor-card-header"><h3 class="pc-monitor-name">${pcEscapeHtml(name)}</h3><span class="pc-status pc-status-${pcStatusClass(status)}">${pcEscapeHtml(status)}</span></div>
            <div class="pc-last-seen"><span class="pc-monitor-label">Last seen</span><span class="pc-monitor-value">${pcTimeAgo(pc.last_seen)}</span></div>
        </article>`;
    }).join("");
}

async function pcLoadRecords(silent = false) {
    if (pcRequestActive) return false;
    pcRequestActive = true;
    pcElement("pcRefreshButton").disabled = true;
    try {
        const response = await fetch("/api/pc-status", { cache: "no-store" });
        if (!response.ok) throw new Error(`PC status request failed (${response.status}).`);
        const statuses = await response.json();
        if (!statuses || typeof statuses !== "object" || Array.isArray(statuses)) {
            throw new Error("PC status response was invalid.");
        }
        pcRecords = Object.entries(statuses).map(([name, pc]) => ({
            id: name,
            name,
            ...pc
        }));
        pcDataLoaded = true;
        pcSetConnection(true);
        pcRenderStats();
        pcRenderCards();
        return true;
    } catch (error) {
        pcRecords = [];
        pcDataLoaded = false;
        pcSetConnection(false);
        pcRenderStats();
        pcRenderCards();
        if (!silent) pcToast(error.message || "Unable to refresh PC status.", true);
        return false;
    } finally {
        pcRequestActive = false;
        pcElement("pcRefreshButton").disabled = false;
    }
}

function pcStartMonitoring() {
    pcRenderStats();
    pcLoadHeartbeatInfo();
    pcLoadRecords(true);
    if (!pcRefreshTimer) {
        pcRefreshTimer = setInterval(() => {
            const route = window.location.hash.replace(/^#\/?/, "");
            if (!document.hidden && route === "pc-monitoring") {
                pcLoadRecords(true);
                pcLoadHeartbeatInfo();
            }
        }, 15000);
    }
}

async function pcLoadHeartbeatInfo() {
    const display = pcElement("pcHeartbeatIp");
    try {
        const response = await fetch("/api/pc-heartbeat-info", { cache: "no-store" });
        if (!response.ok) throw new Error("Heartbeat server information unavailable.");
        const info = await response.json();
        display.textContent = info.server_ip || "Not available";
        display.title = info.heartbeat_url || "";
    } catch {
        display.textContent = "Not available";
        display.removeAttribute("title");
    }
}

async function pcSaveTotal() {
    const value = Number(pcElement("pcTotalInput").value);
    const error = pcElement("pcTotalError");
    const message = !Number.isInteger(value) || value <= 0
        ? "Enter a whole number greater than zero."
        : pcDataLoaded && value < pcRecords.length
                ? "Total PCs cannot be lower than the number of monitored PCs."
                : "";
    if (message) {
        error.textContent = message;
        error.hidden = false;
        pcElement("pcTotalInput").focus();
        return;
    }
    const button = pcElement("pcSaveTotalButton");
    button.disabled = true;

    try {
        localStorage.setItem("labguard-total-pcs", String(value));
    } catch {
        error.textContent = "Unable to save the PC total on this device.";
        error.hidden = false;
        button.disabled = false;
        return;
    }

    pcSettingsTotal = value;
    pcRenderStats();
    pcElement("pcSettingsDialog").close();
    button.disabled = false;
    pcToast("Total PCs saved on this device.");
}

function sleep(milliseconds) {
    return new Promise(resolve => window.setTimeout(resolve, milliseconds));
}

function stopUserFaceEnrollmentCamera() {
    userFaceEnrollmentStream?.getTracks().forEach(track => track.stop());
    userFaceEnrollmentStream = null;
    const video = document.getElementById("userEnrollmentCamera");
    if (video) video.srcObject = null;
    document.getElementById("userEnrollmentCameraFrame")?.classList.remove("is-live");
}

function updateUserFaceEnrollmentProgress(positionIndex, capturedCount, message) {
    const position = USER_FACE_POSITIONS[positionIndex];
    const title = document.getElementById("userEnrollmentStepTitle");
    const instruction = document.getElementById("userEnrollmentInstruction");
    const stepNumber = document.getElementById("userEnrollmentStepNumber");
    const cameraTitle = document.getElementById("userEnrollmentCameraTitle");
    const cameraInstruction = document.getElementById("userEnrollmentCameraInstruction");
    const cameraStep = document.getElementById("userEnrollmentCameraStep");
    const count = document.getElementById("userEnrollmentCount");
    const progress = document.getElementById("userEnrollmentProgress");

    if (position) {
        stepNumber.textContent = `STEP ${positionIndex + 1} OF ${USER_FACE_POSITIONS.length}`;
        title.textContent = position.title;
        instruction.textContent = message || position.instruction;
        cameraStep.textContent = stepNumber.textContent;
        cameraTitle.textContent = position.title;
        cameraInstruction.textContent = message || position.instruction;
    }

    count.textContent = `${capturedCount} / 25`;
    progress.value = capturedCount;
    document.querySelectorAll("[data-capture-position]").forEach(step => {
        const stepIndex = USER_FACE_POSITIONS.findIndex(item => item.name === step.dataset.capturePosition);
        step.classList.toggle("current", stepIndex === positionIndex);
        step.classList.toggle("complete", stepIndex < positionIndex);
    });
}

function captureUserFaceFrame() {
    const video = document.getElementById("userEnrollmentCamera");
    const canvas = document.getElementById("userEnrollmentCanvas");
    if (video.readyState < HTMLMediaElement.HAVE_CURRENT_DATA || !video.videoWidth) {
        throw new Error("The camera is not providing a video frame. Check camera permission and try again.");
    }

    canvas.getContext("2d").drawImage(video, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL("image/jpeg", 0.85);
}

async function startUserFaceEnrollment() {
    if (userFaceEnrollmentActive) return;

    const username = document.getElementById("enrollmentUsername").value.trim();
    const department = document.getElementById("enrollmentDepartment").value.trim();
    const userType = document.getElementById("enrollmentUserType").value;
    const year = document.getElementById("enrollmentYear").value;
    const status = document.getElementById("userEnrollmentStatus");
    const startButton = document.getElementById("userEnrollmentStartButton");

    if (!username || !department || !userType || (userType === "student" && !year)) {
        status.textContent = "Enter a username, department, user type, and student year before starting.";
        return;
    }

    if (!navigator.mediaDevices?.getUserMedia) {
        status.textContent = "Camera access requires localhost or a secure HTTPS connection.";
        return;
    }

    userFaceEnrollmentActive = true;
    startButton.disabled = true;
    startButton.textContent = "Capturing...";
    status.textContent = "Requesting camera access...";
    const images = Object.fromEntries(USER_FACE_POSITIONS.map(position => [position.name, []]));
    let capturedCount = 0;

    try {
        userFaceEnrollmentStream = await navigator.mediaDevices.getUserMedia({
            video: { width: { ideal: 640 }, height: { ideal: 480 }, facingMode: "user" },
            audio: false
        });

        const video = document.getElementById("userEnrollmentCamera");
        video.srcObject = userFaceEnrollmentStream;
        await video.play();
        document.getElementById("userEnrollmentCameraFrame").classList.add("is-live");
        status.textContent = "Camera ready. Follow each pose prompt.";

        for (const [positionIndex, position] of USER_FACE_POSITIONS.entries()) {
            updateUserFaceEnrollmentProgress(positionIndex, capturedCount);
            await sleep(2000);

            for (let imageIndex = 0; imageIndex < USER_FACE_IMAGES_PER_POSITION; imageIndex++) {
                const instruction = `${position.instruction} Capture ${imageIndex + 1} of ${USER_FACE_IMAGES_PER_POSITION}.`;
                document.getElementById("userEnrollmentInstruction").textContent = instruction;
                document.getElementById("userEnrollmentCameraInstruction").textContent = instruction;
                await sleep(700);
                images[position.name].push(captureUserFaceFrame());
                capturedCount++;
                updateUserFaceEnrollmentProgress(positionIndex, capturedCount, instruction);
            }
        }

        document.getElementById("userEnrollmentStepNumber").textContent = "PROCESSING";
        document.getElementById("userEnrollmentStepTitle").textContent = "SAVING FACE DATA";
        document.getElementById("userEnrollmentInstruction").textContent = "Generating embeddings and saving the registered user.";
        document.getElementById("userEnrollmentCameraStep").textContent = "PROCESSING";
        document.getElementById("userEnrollmentCameraTitle").textContent = "SAVING FACE DATA";
        document.getElementById("userEnrollmentCameraInstruction").textContent = "Generating embeddings and saving the registered user.";
        status.textContent = "Processing 25 images. Please wait...";

        const response = await fetch("/api/enroll", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                username,
                department,
                type: userType,
                year: userType === "student" ? year : "Staff",
                images
            })
        });
        const result = await response.json();
        if (!response.ok || !result.success) {
            throw new Error(result.message || "Face registration failed.");
        }

        document.getElementById("userEnrollmentStepNumber").textContent = "COMPLETE";
        document.getElementById("userEnrollmentStepTitle").textContent = "REGISTRATION SAVED";
        document.getElementById("userEnrollmentInstruction").textContent = "The registered user list has been refreshed.";
        status.textContent = `Registered ${username}.`;
        await loadAuthorizedUsers();
        document.getElementById("enrollmentUsername").value = "";
        document.getElementById("enrollmentDepartment").value = "";
        document.getElementById("enrollmentUserType").value = "";
        document.getElementById("enrollmentYear").value = "";
        updateEnrollmentYearField();
    } catch (error) {
        console.error("Face registration error:", error);
        const message = error.name === "NotAllowedError"
            ? "Camera permission was denied. Allow camera access in the browser and try again."
            : error.message;
        status.textContent = message;
        document.getElementById("userEnrollmentStepTitle").textContent = "REGISTRATION FAILED";
        document.getElementById("userEnrollmentInstruction").textContent = message;
    } finally {
        stopUserFaceEnrollmentCamera();
        userFaceEnrollmentActive = false;
        startButton.disabled = false;
        startButton.textContent = "Start 25-Image Capture";
    }
}

function renderAuthorizedUsers() {
    const query = document.getElementById("authorizedUserSearch").value.trim().toLowerCase();
    const department = document.getElementById("authorizedDepartmentFilter").value;
    const userType = document.getElementById("authorizedTypeFilter").value;
    const year = document.getElementById("authorizedYearFilter").value;
    const users = authorizedUsers.filter(user => {
        const name = String(user.username || "");
        const userDepartment = String(user.department || "");
        const userYear = String(user.year || "");
        const type = String(user.type || (userYear.toLowerCase() === "staff" ? "staff" : "student"));
        return (!query || `${name} ${userDepartment}`.toLowerCase().includes(query)) &&
            (department === "all" || userDepartment === department) &&
            (userType === "all" || type === userType) &&
            (year === "all" || userYear === year);
    });

    document.getElementById("authorizedUserCount").textContent =
        `${users.length} of ${authorizedUsers.length} users`;
    const list = document.getElementById("registeredUsersList");
    list.classList.toggle("is-list", users.length > 0);
    list.innerHTML = users.length
        ? users.map(user => {
            const username = user.username || "Unknown user";
            const details = `${user.department || "Department not set"} · ${user.type || (String(user.year || "").toLowerCase() === "staff" ? "staff" : "student")}${user.year && String(user.year).toLowerCase() !== "staff" ? ` · ${user.year}` : ""}`;
            return `<article class="registered-user-row"><div class="registered-user-details"><strong>${pcEscapeHtml(username)}</strong><span>${pcEscapeHtml(details)}</span></div><button class="registered-user-delete" type="button" data-delete-user-id="${pcEscapeHtml(user.id)}" aria-label="Delete ${pcEscapeHtml(username)}" title="Delete user"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2m-11 0 1 14h12l1-14M10 11v5m4-5v5"/></svg></button></article>`;
        }).join("")
        : `<strong>${authorizedUsers.length ? "No users match these filters" : "No authorized users found"}</strong><span>${authorizedUsers.length ? "Adjust the filters to see more users." : "Authorized users will appear here after enrollment."}</span>`;
}

async function loadAuthorizedUsers() {
    if (authorizedUsersRequestActive) return;
    authorizedUsersRequestActive = true;
    const list = document.getElementById("registeredUsersList");
    try {
        const response = await fetch("/api/authorized-users", { cache: "no-store" });
        if (!response.ok) throw new Error("Could not load authorized users from MongoDB.");
        authorizedUsers = await response.json();

        const departmentFilter = document.getElementById("authorizedDepartmentFilter");
        const selectedDepartment = departmentFilter.value;
        const departments = [...new Set(authorizedUsers.map(user => user.department).filter(Boolean))].sort();
        departmentFilter.replaceChildren(new Option("All Departments", "all"));
        departments.forEach(value => departmentFilter.add(new Option(value, value)));
        if (departments.includes(selectedDepartment)) departmentFilter.value = selectedDepartment;

        const yearFilter = document.getElementById("authorizedYearFilter");
        const selectedYear = yearFilter.value;
        const years = [...new Set(authorizedUsers.map(user => user.year).filter(year => year && year.toLowerCase() !== "staff"))].sort();
        yearFilter.replaceChildren(new Option("All Years", "all"));
        years.forEach(value => yearFilter.add(new Option(value, value)));
        if (years.includes(selectedYear)) yearFilter.value = selectedYear;
        renderAuthorizedUsers();
    } catch (error) {
        document.getElementById("authorizedUserCount").textContent = "Unavailable";
        list.classList.remove("is-list");
        list.innerHTML = `<strong>Could not load authorized users</strong><span>${pcEscapeHtml(error.message)}</span>`;
    } finally {
        authorizedUsersRequestActive = false;
    }
}

function normalizeAlertTime(value) {
    const time = String(value || "").trim();
    return /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(time) ? time : "";
}

function alertRecordsChanged(previous, next) {
    return previous.length !== next.length || next.some((event, index) =>
        previous[index]?.id !== event.id || previous[index]?.timestamp !== event.timestamp
    );
}

function updateAlertEventSummary(kind, records) {
    const viewId = kind === "unauthorized" ? "unauthorized-entry-view" : "restricted-object-alert-view";
    const summary = document.getElementById(viewId).querySelectorAll(".alert-stat-value");
    summary[0].textContent = String(records.length);
    summary[1].textContent = String(records.filter(event => isTodayTimestamp(event.timestamp)).length);
}

function renderAlertEvents(kind) {
    const isUnauthorized = kind === "unauthorized";
    const viewId = isUnauthorized ? "unauthorized-entry-view" : "restricted-object-alert-view";
    const listId = isUnauthorized ? "unauthorizedEventsList" : "restrictedEventsList";
    const view = document.getElementById(viewId);
    const list = document.getElementById(listId);
    const inputs = view.querySelectorAll(".alert-filter-bar input");
    const [rawStartTime, rawEndTime, date] = Array.from(inputs, input => input.value);
    const startTime = normalizeAlertTime(rawStartTime);
    const endTime = normalizeAlertTime(rawEndTime);
    const records = alertEvents[kind];
    updateAlertEventSummary(kind, records);

    const filtered = records.filter(event => {
        const timestamp = new Date(event.timestamp);
        if (Number.isNaN(timestamp.getTime())) return false;
        const eventDate = `${timestamp.getFullYear()}-${String(timestamp.getMonth() + 1).padStart(2, "0")}-${String(timestamp.getDate()).padStart(2, "0")}`;
        const eventTime = `${String(timestamp.getHours()).padStart(2, "0")}:${String(timestamp.getMinutes()).padStart(2, "0")}`;
        const matchesTime = startTime && endTime
            ? startTime <= endTime
                ? eventTime >= startTime && eventTime <= endTime
                : eventTime >= startTime || eventTime <= endTime
            : (!startTime || eventTime >= startTime) &&
                (!endTime || eventTime <= endTime);
        return (!date || eventDate === date) && matchesTime;
    });

    list.classList.toggle("alert-empty-state", filtered.length === 0);
    list.classList.toggle("alert-event-list", filtered.length > 0);
    if (!filtered.length) {
        list.innerHTML = `<strong>${records.length ? "No events match these filters" : isUnauthorized ? "No unauthorized-entry events" : "No restricted-object detections"}</strong><span>${records.length ? "Adjust the date or time filters to see more records." : "New detection records will appear here."}</span>`;
        return;
    }

    list.innerHTML = filtered.map(event => {
        const timestamp = formatAlertTimestamp(event.timestamp);
        const detail = isUnauthorized
            ? `Similarity ${Number(event.similarity || 0).toFixed(2)}`
            : restrictedObjectAlertMessage(event.detections);
        const imageLabel = isUnauthorized ? "Unauthorized entry" : "Restricted-object";
        const image = event.image_url
            ? `<a class="alert-event-image-link" href="${pcEscapeHtml(event.image_url)}" target="_blank" rel="noopener noreferrer"><img class="alert-event-image" src="${pcEscapeHtml(event.image_url)}" alt="${imageLabel} snapshot from ${pcEscapeHtml(timestamp)}" loading="lazy"></a>`
            : "";
        const imageClass = image ? " has-image" : "";
        const actions = event.image_url
            ? `<div class="alert-event-actions"><button class="alert-event-menu-toggle" type="button" data-alert-menu-toggle aria-haspopup="menu" aria-expanded="false" aria-label="More image actions" title="More actions"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button><div class="alert-event-menu" role="menu" hidden><button class="alert-event-delete" type="button" role="menuitem" data-delete-alert-id="${pcEscapeHtml(event.id)}" data-alert-kind="${isUnauthorized ? "unauthorized" : "restricted"}"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true"><path d="M3 6h18M8 6V4h8v2m-11 0 1 14h12l1-14M10 11v5m4-5v5"/></svg><span>Delete image and record</span></button></div></div>`
            : "";
        return `<article class="alert-event-row${imageClass}">${actions}${image}<div class="alert-event-content"><div class="alert-event-meta"><strong>${pcEscapeHtml(timestamp)}</strong></div><p>${pcEscapeHtml(detail)}</p></div></article>`;
    }).join("");
}

async function loadAlertEvents(kind) {
    if (alertEventRequestsActive[kind]) return;
    alertEventRequestsActive[kind] = true;
    const endpoint = kind === "unauthorized"
        ? "/api/alerts/unauthorized"
        : "/api/alerts/restricted-objects";
    const list = document.getElementById(kind === "unauthorized" ? "unauthorizedEventsList" : "restrictedEventsList");
    try {
        const response = await fetch(endpoint, { cache: "no-store" });
        if (!response.ok) throw new Error("Could not load event records from MongoDB.");
        alertEvents[kind] = await response.json();
        renderAlertEvents(kind);
    } catch (error) {
        list.className = "alert-empty-state";
        list.innerHTML = `<strong>Event records unavailable</strong><span>${pcEscapeHtml(error.message)}</span>`;
    } finally {
        alertEventRequestsActive[kind] = false;
    }
}

async function getDashboardData(url) {
    const response = await fetch(url, { cache: "no-store" });
    if (!response.ok) throw new Error(`Request failed (${response.status}).`);
    return response.json();
}

async function loadDashboardSummary() {
    if (dashboardSummaryRequestActive) return;
    dashboardSummaryRequestActive = true;

    try {
        const result = await Promise.allSettled([
            getDashboardData("/api/pc-status")
        ]);
        if (result[0].status === "fulfilled") {
            const pcs = Object.values(result[0].value);
            const online = pcs.filter(pc => String(pc.status).toUpperCase() === "ONLINE").length;
            const total = pcSettingsTotal || pcs.length;
            document.getElementById("dashboardPCCount").textContent = total ? `${online} / ${total}` : String(online);
            document.getElementById("dashboardPCNote").textContent = pcs.length
                ? `${pcs.length - online} offline or sleeping`
                : "No PCs are reporting";
        }
    } finally {
        dashboardSummaryRequestActive = false;
    }
}

function refreshActiveRouteData() {
    if (document.hidden) return;
    const route = window.location.hash.replace(/^#\/?/, "") || "dashboard";
    if (route === "dashboard" || route === "live-cameras") {
        loadDashboardSummary();
    } else if (route === "user-management") {
        loadAuthorizedUsers();
    }
}

function startLiveDataRefresh() {
    if (liveDataRefreshTimer) return;
    liveDataRefreshTimer = window.setInterval(refreshActiveRouteData, 15000);
    document.addEventListener("visibilitychange", () => {
        if (!document.hidden) {
            refreshActiveRouteData();
            pollAlertNotifications();
        }
    });
}

async function loadDashboardPeopleCount() {
    if (dashboardPeopleRequestActive) return;
    dashboardPeopleRequestActive = true;

    const count = document.getElementById("dashboardPeopleCount");
    const note = document.getElementById("dashboardPeopleNote");
    try {
        const result = await getDashboardData("/api/live-people-count");
        if (result.available && Number.isInteger(result.count)) {
            count.textContent = String(result.count);
            note.textContent = "Live · CAM02";
        } else {
            count.textContent = "--";
            note.textContent = result.updated_at ? "CAM02 unavailable" : "Waiting for CAM02";
        }
    } catch {
        count.textContent = "--";
        note.textContent = "CAM02 unavailable";
    } finally {
        dashboardPeopleRequestActive = false;
    }
}

function startDashboardPeopleRefresh() {
    loadDashboardPeopleCount();
    if (dashboardPeopleRefreshTimer) return;

    dashboardPeopleRefreshTimer = window.setInterval(() => {
        const route = window.location.hash.replace(/^#\/?/, "") || "dashboard";
        if (!document.hidden && (route === "dashboard" || route === "live-cameras")) {
            loadDashboardPeopleCount();
        }
    }, 2000);
}

async function loadDashboardCameras() {
    try {
        const cameras = await getDashboardData("/api/cameras");
        cameras.forEach(camera => {
            const tile = document.querySelector(`[data-camera-id="${camera.camera_id}"]`);
            if (!tile) return;
            const configured = Boolean(camera.enabled && camera.ip);
            const image = tile.querySelector(".camera-stream");
            const status = tile.querySelector(".camera-stream-label");
            tile.classList.toggle("is-configured", configured);
            tile.querySelector(".camera-network-status strong").textContent = camera.label || camera.camera_id;
            tile.classList.remove("is-streaming");
            window.clearTimeout(image.streamTimeout);
            image.onload = () => {
                tile.classList.add("is-streaming");
                status.textContent = "Live";
                window.clearTimeout(image.streamTimeout);
            };
            image.onerror = () => {
                tile.classList.remove("is-streaming");
                image.hidden = true;
                status.textContent = "Stream unavailable";
                window.clearTimeout(image.streamTimeout);
            };

            if (!configured) {
                image.removeAttribute("src");
                image.hidden = true;
                status.textContent = "Not configured";
                return;
            }

            image.hidden = false;
            status.textContent = "Connecting to stream...";
            image.src = `/camera-stream/${encodeURIComponent(camera.camera_id)}`;
            image.streamTimeout = window.setTimeout(() => {
                if (image.naturalWidth > 0) {
                    tile.classList.add("is-streaming");
                    status.textContent = "Live";
                    return;
                }
                image.removeAttribute("src");
                image.hidden = true;
                status.textContent = "Stream unavailable";
            }, 10000);
        });
    } catch {
        document.querySelectorAll(".camera-card[data-camera-id]").forEach(tile => {
            tile.querySelector(".camera-stream-label").textContent = "Camera settings unavailable";
        });
    }
}

function stopDashboardCameras() {
    document.querySelectorAll(".camera-card[data-camera-id]").forEach(tile => {
        const image = tile.querySelector(".camera-stream");
        window.clearTimeout(image.streamTimeout);
        image.onload = null;
        image.onerror = null;
        image.removeAttribute("src");
        image.hidden = true;
        tile.classList.remove("is-streaming");
    });
}

function renderRoute() {

    const requestedRoute =
        window.location.hash.replace(/^#\/?/, "") || "dashboard";

    const route = [
        "dashboard",
        "live-cameras",
        "user-management",
        "announcements",
        "pc-monitoring",
        "settings",
        "unauthorized-entry",
        "restricted-object-alert"
    ].includes(requestedRoute)
        ? requestedRoute
        : "dashboard";

    const isUnauthorizedPage =
        route === "unauthorized-entry";

    const isRestrictedPage =
        route === "restricted-object-alert";

    const isUserManagementPage =
        route === "user-management";

    const isAnnouncementsPage =
        route === "announcements";

    const isPcMonitoringPage =
        route === "pc-monitoring";

    const isSettingsPage =
        route === "settings";

    document
        .getElementById("dashboard-view")
        .hidden = isUnauthorizedPage || isRestrictedPage || isAnnouncementsPage || isUserManagementPage || isPcMonitoringPage || isSettingsPage;

    document
        .getElementById("pc-monitoring-view")
        .hidden = !isPcMonitoringPage;

    document
        .getElementById("camera-settings-view")
        .hidden = !isSettingsPage;

    if (isPcMonitoringPage) {
        pcStartMonitoring();
    }

    document
        .getElementById("user-management-view")
        .hidden = !isUserManagementPage;

    document
        .getElementById("announcements-view")
        .hidden = !isAnnouncementsPage;

    document
        .getElementById("unauthorized-entry-view")
        .hidden = !isUnauthorizedPage;

    document
        .getElementById("restricted-object-alert-view")
        .hidden = !isRestrictedPage;

    if (isUserManagementPage) loadAuthorizedUsers();
    if (isUnauthorizedPage) loadAlertEvents("unauthorized");
    if (isRestrictedPage) loadAlertEvents("restricted");
    if (route === "dashboard" || route === "live-cameras") {
        loadDashboardSummary();
        loadDashboardCameras();
        startDashboardPeopleRefresh();
    } else {
        stopDashboardCameras();
        window.clearInterval(dashboardPeopleRefreshTimer);
        dashboardPeopleRefreshTimer = null;
    }

    const announcementPanel =
        document.getElementById("announcementPanel");

    const announcementPanelTarget =
        document.getElementById(
            isAnnouncementsPage
                ? "announcementPagePanelHost"
                : "announcementPanelSlot"
        );

    if (announcementPanel.parentElement !== announcementPanelTarget) {
        announcementPanelTarget.appendChild(announcementPanel);
    }

    document
        .querySelectorAll(".nav-item[data-route]")
        .forEach(item => {
            item.classList.toggle(
                "active",
                item.dataset.route === route
            );
        });

    if (route === "live-cameras") {
        requestAnimationFrame(() => {
            document
                .getElementById("live-cameras-section")
                .scrollIntoView({ behavior: "smooth", block: "start" });
        });
    } else {
        window.scrollTo(0, 0);
    }
}

function bindPcMonitoringControls() {

    pcElement("pcSearchInput").addEventListener("input", pcRenderCards);
    pcElement("pcStatusFilter").addEventListener("change", pcRenderCards);
    pcElement("pcSortFilter").addEventListener("change", pcRenderCards);

    pcElement("pcClearFiltersButton").addEventListener("click", () => {
        pcElement("pcSearchInput").value = "";
        pcElement("pcStatusFilter").value = "all";
        pcElement("pcSortFilter").value = "recent";
        pcRenderCards();
    });

    pcElement("pcTotalInput").addEventListener("input", () => {
        pcElement("pcTotalError").hidden = true;
        pcElement("pcTotalInput").removeAttribute("aria-invalid");
    });

    document.addEventListener("click", async event => {
        if (event.target.closest('[data-close="pc-settings"]')) {
            pcElement("pcSettingsDialog").close();
            return;
        }
        if (event.target === pcElement("pcSettingsDialog")) {
            pcElement("pcSettingsDialog").close();
        }
        if (event.target.closest("#pcEditTotalButton")) {
            pcElement("pcTotalInput").value = Number.isInteger(pcSettingsTotal)
                ? String(pcSettingsTotal)
                : "";
            pcElement("pcTotalError").hidden = true;
            pcElement("pcTotalInput").focus();
            pcElement("pcSettingsDialog").showModal();
            return;
        }
        if (event.target.closest("#pcSaveTotalButton")) {
            await pcSaveTotal();
            return;
        }
        if (event.target.closest("#pcRefreshButton")) {
            if (await pcLoadRecords(false)) pcToast("PC statuses refreshed.");
            return;
        }

    });

}

initializeTheme();
initializeAdminName();
bindCameraSettings();
bindPcMonitoringControls();
document.querySelectorAll(".camera-card[data-camera-id]").forEach(tile => {
    tile.addEventListener("click", () => openFullscreen(tile));
    tile.querySelector(".fullscreen").addEventListener("click", event => {
        event.stopPropagation();
        openFullscreen(tile);
    });
});
document.getElementById("authorizedUserSearch").addEventListener("input", renderAuthorizedUsers);
document.getElementById("authorizedDepartmentFilter").addEventListener("change", renderAuthorizedUsers);
document.getElementById("authorizedTypeFilter").addEventListener("change", renderAuthorizedUsers);
document.getElementById("authorizedYearFilter").addEventListener("change", renderAuthorizedUsers);
document.getElementById("registeredUsersList").addEventListener("click", async event => {
    const button = event.target.closest("[data-delete-user-id]");
    if (!button) return;

    const user = authorizedUsers.find(item => item.id === button.dataset.deleteUserId);
    if (!user) return;

    const username = user.username || "this user";
    if (!window.confirm(`Delete ${username} and its saved face data? This cannot be undone.`)) return;

    button.disabled = true;
    try {
        const response = await fetch(`/api/authorized-users/${encodeURIComponent(user.id)}`, {
            method: "DELETE"
        });
        const result = await response.json().catch(() => ({}));
        if (!response.ok || !result.success) {
            throw new Error(result.message || "Could not delete authorized user.");
        }

        await loadAuthorizedUsers();
        pcToast(`${username} deleted.`);
    } catch (error) {
        button.disabled = false;
        pcToast(error.message, true);
    }
});
document.querySelectorAll("#unauthorizedEventsList, #restrictedEventsList").forEach(list => {
    list.addEventListener("click", async event => {
        const menuToggle = event.target.closest("[data-alert-menu-toggle]");
        if (menuToggle) {
            const menu = menuToggle.nextElementSibling;
            const shouldOpen = menu.hidden;
            list.querySelectorAll(".alert-event-menu").forEach(item => { item.hidden = true; });
            list.querySelectorAll("[data-alert-menu-toggle]").forEach(item => {
                item.setAttribute("aria-expanded", "false");
            });
            menu.hidden = !shouldOpen;
            menuToggle.setAttribute("aria-expanded", String(shouldOpen));
            return;
        }

        list.querySelectorAll(".alert-event-menu").forEach(menu => { menu.hidden = true; });
        list.querySelectorAll("[data-alert-menu-toggle]").forEach(item => {
            item.setAttribute("aria-expanded", "false");
        });
        const button = event.target.closest("[data-delete-alert-id]");
        if (!button) return;

        const kind = button.dataset.alertKind;
        const record = alertEvents[kind]?.find(item => item.id === button.dataset.deleteAlertId);
        if (!record) return;
        if (!window.confirm("Delete this image and its alert record? This cannot be undone.")) return;

        button.disabled = true;
        const endpointKind = kind === "unauthorized" ? "unauthorized" : "restricted-objects";
        try {
            const response = await fetch(`/api/alerts/${endpointKind}/${encodeURIComponent(record.id)}`, {
                method: "DELETE"
            });
            const result = await response.json().catch(() => ({}));
            if (!response.ok || !result.success) {
                throw new Error(result.message || "Could not delete alert record.");
            }

            alertEvents[kind] = alertEvents[kind].filter(item => item.id !== record.id);
            renderAlertEvents(kind);
            pcToast("Image and alert record deleted.");
        } catch (error) {
            button.disabled = false;
            pcToast(error.message, true);
        }
    });
});
document.querySelectorAll("#unauthorized-entry-view .alert-filter-bar input").forEach(input => {
    const applyFilter = () => renderAlertEvents("unauthorized");
    input.addEventListener("input", applyFilter);
    input.addEventListener("change", applyFilter);
});
document.querySelectorAll("#restricted-object-alert-view .alert-filter-bar input").forEach(input => {
    input.addEventListener("input", () => renderAlertEvents("restricted"));
});
document.getElementById("userEnrollmentStartButton").addEventListener("click", startUserFaceEnrollment);

document
    .querySelectorAll(".nav-item")
    .forEach(item => {
        item.addEventListener("click", function(event) {
            event.preventDefault();

            if (this.dataset.route) {
                const destination = this.getAttribute("href");

                if (window.location.hash === destination) {
                    renderRoute();
                } else {
                    window.location.hash = destination;
                }

                return;
            }

            document
                .querySelectorAll(".nav-item")
                .forEach(nav => nav.classList.remove("active"));

            this.classList.add("active");
        });
    });

window.addEventListener("hashchange", renderRoute);
renderRoute();


function clearUnauthorizedEventFilters() {

    document
        .querySelectorAll(
            "#unauthorized-entry-view .unauthorized-filter-bar input"
        )
        .forEach(input => {
            input.value = "";
        });

    renderAlertEvents("unauthorized");

}


function clearRestrictedObjectFilters() {

    document
        .querySelectorAll(
            "#restricted-object-alert-view .restricted-filter-bar input"
        )
        .forEach(input => {
            input.value = "";
        });

    renderAlertEvents("restricted");

}


function clearAuthorizedUserFilters() {

    const filters =
        document.querySelector(
            "#user-management-view .registered-user-filters"
        );

    filters
        .querySelectorAll("input")
        .forEach(input => {
            input.value = "";
        });

    filters
        .querySelectorAll("select")
        .forEach(select => {
            select.selectedIndex = 0;
        });

    renderAuthorizedUsers();

}


function applyAuthorizedUserFilters() {

    renderAuthorizedUsers();

}


function updateEnrollmentYearField() {

    const userType =
        document.getElementById("enrollmentUserType").value;

    const yearField =
        document.getElementById("enrollmentYearField");

    const yearSelect =
        document.getElementById("enrollmentYear");

    const isStudent = userType === "student";

    yearField.hidden = !isStudent;
    yearSelect.disabled = !isStudent;

    if (!isStudent) {
        yearSelect.value = "";
    }

}


/* =========================================================
   CLEAR ANNOUNCEMENT
========================================================= */

function selectAnnouncement(button) {

    document
        .getElementById("announcementInput")
        .value = button.dataset.message;

}


function clearAnnouncement() {

    document
        .getElementById(
            "announcementInput"
        )
        .value = "";

}


/* =========================================================
   SEND ANNOUNCEMENT
========================================================= */

function setAnnouncementStatus(message, state = "ready") {
    document.getElementById("announcementStatusText").textContent = message;
    document.getElementById("announcementStatus").dataset.state = state;
}

async function readVoiceResponse(response) {
    const result = await response.json().catch(() => ({}));
    if (!response.ok || result.success === false) {
        throw new Error(result.error || `Voice service request failed (${response.status}).`);
    }
    return result;
}

async function pollAnnouncementStatus() {
    try {
        const response = await fetch("/voice/status", { cache: "no-store" });
        const result = await readVoiceResponse(response);
        if (result.status === "Playing...") {
            setAnnouncementStatus(result.status, "active");
            announcementPollTimer = window.setTimeout(pollAnnouncementStatus, 500);
            return;
        }

        setAnnouncementStatus(result.error || result.status, result.status === "Error" ? "error" : "ready");
        document.querySelector(".send-announcement").disabled = false;
    } catch (error) {
        setAnnouncementStatus(error.message, "error");
        document.querySelector(".send-announcement").disabled = false;
    }
}

async function sendAnnouncement() {
    const input = document.getElementById("announcementInput");
    const sendButton = document.querySelector(".send-announcement");
    const message = input.value.trim();

    if (!message) {
        setAnnouncementStatus("Enter a message before sending.", "error");
        input.focus();
        return;
    }
    if (message.length > 500) {
        setAnnouncementStatus("Messages must be 500 characters or fewer.", "error");
        input.focus();
        return;
    }

    window.clearTimeout(announcementPollTimer);
    sendButton.disabled = true;
    setAnnouncementStatus("Generating speech...", "active");

    try {
        const response = await fetch("/voice/speak", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ message })
        });
        const result = await readVoiceResponse(response);
        input.value = "";
        setAnnouncementStatus(result.status || "Speech generated.", "active");
        announcementPollTimer = window.setTimeout(pollAnnouncementStatus, 500);
    } catch (error) {
        setAnnouncementStatus(error.message, "error");
        sendButton.disabled = false;
    }
}


/* =========================================================
   CAMERA FULLSCREEN
========================================================= */

function openFullscreen(element) {
    const camera = element.closest(".camera-card");
    if (!camera || !camera.requestFullscreen) return;

    if (document.fullscreenElement === camera) {
        document.exitFullscreen();
        return;
    }

    camera.requestFullscreen().catch(() => {});
}


/* =========================================================
   VIEW ALL CAMERAS
========================================================= */

function viewAllCameras() {
    window.location.hash = "#/settings";
}


/* =========================================================
   NOTIFICATION
========================================================= */

function showNotification() {
    const panel = document.getElementById("notificationPanel");
    const button = document.getElementById("notificationButton");
    const isOpening = panel.hidden;
    panel.hidden = !isOpening;
    button.setAttribute("aria-expanded", String(isOpening));

    if (isOpening) {
        alertNotifications = alertNotifications.map(event => ({ ...event, unread: false }));
        renderAlertNotifications();
    }
}

document.getElementById("notificationButton").addEventListener("click", showNotification);
document.getElementById("notificationList").addEventListener("click", event => {
    const item = event.target.closest("[data-notification-route]");
    if (!item) return;
    document.getElementById("notificationPanel").hidden = true;
    document.getElementById("notificationButton").setAttribute("aria-expanded", "false");
    window.location.hash = item.dataset.notificationRoute;
});
document.addEventListener("click", event => {
    if (event.target.closest(".notification, .notification-panel")) return;
    document.getElementById("notificationPanel").hidden = true;
    document.getElementById("notificationButton").setAttribute("aria-expanded", "false");
});
document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    document.getElementById("notificationPanel").hidden = true;
    document.getElementById("notificationButton").setAttribute("aria-expanded", "false");
});

startAlertNotifications();
startLiveDataRefresh();


const introScreen = document.getElementById("introScreen");

if (introScreen) {
    const finishIntro = () => {
        introScreen.remove();
        document.body.classList.remove("intro-active");
    };

    introScreen.addEventListener("animationend", event => {
        if (event.target === introScreen && event.animationName === "intro-screen-out") {
            finishIntro();
        }
    });

    window.setTimeout(finishIntro, 2200);
}

