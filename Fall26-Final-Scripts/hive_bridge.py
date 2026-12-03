
import json
import paho.mqtt.client as mqtt
from paho.mqtt.client import CallbackAPIVersion, MQTTv5


# ==========================================
# LOCAL MQTT SETTINGS
# ==========================================
LOCAL_BROKER = "127.0.0.1"
LOCAL_PORT = 1883


# ==========================================
# HIVEMQ CLOUD SETTINGS
# ==========================================
HIVE_BROKER = "ba37807526404d90b709b31aaac053a2.s1.eu.hivemq.cloud"
HIVE_PORT = 8883

HIVE_USERNAME = "ems_pi5"
HIVE_PASSWORD = "ece493Fall"


# ==========================================
# CONTROL STATE
# ==========================================
app_mode = "auto"

# Stores the latest Prediction command.
DEFAULT_PREDICTION = json.dumps({
    "source": "startup_default",
    "mode_text": "GRID",
    "mode": 2
})
last_prediction_payload = DEFAULT_PREDICTION
startup_default_sent = False


# ==========================================
# LOCAL MQTT CALLBACKS
# ==========================================
def on_local_connect(client, userdata, flags, reason_code, properties):
    global startup_default_sent
    if reason_code == 0:
        print("Connected to local MQTT broker")

        client.subscribe("solar/battery/#")
        client.subscribe("pzem/#")
        client.subscribe("prediction/mode_select")
        client.subscribe("ems/control/local_mode")

        # Actual EMS power-source status
        client.subscribe("ems/status/current_mode")

        print("Subscribed to:")
        print("  solar/battery/#")
        print("  pzem/#")
        print("  prediction/mode_select")
        print("  ems/control/local_mode")
        print("  ems/status/current_mode")

        # Send the selected control mode to the local GUI.
        client.publish("ems/status/selected_mode", app_mode, qos=1, retain=True)

        # Publish the initial Grid recommendation only once per bridge start.
        # The prediction service will subsequently publish its own decisions.
        if not startup_default_sent:
            result = client.publish(
                "prediction/mode_select", DEFAULT_PREDICTION, qos=1
            )
            if result.rc == mqtt.MQTT_ERR_SUCCESS:
                startup_default_sent = True
                print("Initial prediction set to GRID")
            else:
                print(f"Could not publish initial prediction: {result.rc}")

    else:
        print(f"Local MQTT connection failed: {reason_code}")


def on_local_message(client, userdata, message):
    global last_prediction_payload

    topic = message.topic
    payload = message.payload.decode("utf-8")

    if topic == "ems/control/local_mode":
        process_mode_request(payload, source="local_gui")
        return

    # ======================================
    # PREDICTION CONTROL MESSAGE
    # ======================================
    if topic == "prediction/mode_select":
        last_prediction_payload = payload

        print(f"Prediction command received: {payload}")

        if app_mode == "auto":
            local_client.publish(
                "relay___mode/mode_select",
                payload,
                qos=1
            )

            print("AUTO mode active: Prediction command forwarded to EMS")

        else:
            print(
                f"{app_mode.upper()} override active: "
                "Prediction command ignored"
            )

        return

    # ======================================
    # BATTERY / PZEM / EMS STATUS DATA
    # ======================================
    print(f"Local topic: {topic}")
    print(f"Payload: {payload}")

    # Keep the actual EMS mode available
    # for newly connected Flutter clients.
    retain_status = (topic == "ems/status/current_mode")

    result = cloud_client.publish(
        topic,
        payload,
        qos=1,
        retain=retain_status
    )

    if result.rc == mqtt.MQTT_ERR_SUCCESS:
        print("Forwarded to HiveMQ")
    else:
        print(f"Failed to forward to HiveMQ: {result.rc}")

    print()


# ==========================================
# HIVEMQ CALLBACKS
# ==========================================
def on_cloud_connect(client, userdata, flags, reason_code, properties):
    if reason_code == 0:
        print("Connected to HiveMQ Cloud")

        client.subscribe(
            "ems/control/mode",
            qos=1
        )

        print("Subscribed to ems/control/mode")

    else:
        print(f"HiveMQ connection failed: {reason_code}")


def process_mode_request(mode, source="flutter_app"):
    global app_mode, last_prediction_payload
    mode = mode.lower().strip()
    if mode not in ("auto", "grid", "battery"):
        print(f"Unknown mode received: {mode}")
        return

    app_mode = mode
    print(f"{source} requested mode: {mode}")

    # Keep the local touchscreen selector synchronized with remote requests.
    local_client.publish("ems/status/selected_mode", mode, qos=1, retain=True)

    if mode in ("grid", "battery"):
        payload = json.dumps({
            "source": source,
            "mode_text": mode.upper(),
            "mode": 2 if mode == "grid" else 1
        })
        local_client.publish("relay___mode/mode_select", payload, qos=1)
        print(f"Manual {mode.upper()} mode activated")
    else:
        # Restore the most recent prediction (Grid is the startup fallback).
        local_client.publish(
            "relay___mode/mode_select", last_prediction_payload, qos=1
        )
        print("AUTO mode activated; latest prediction restored")


def on_cloud_message(client, userdata, message):
    process_mode_request(message.payload.decode("utf-8"), source="flutter_app")


# ==========================================
# CREATE HIVEMQ CLIENT
# ==========================================
cloud_client = mqtt.Client(
    callback_api_version=CallbackAPIVersion.VERSION2,
    client_id="hive_bridge_cloud",
    protocol=MQTTv5
)

cloud_client.username_pw_set(
    HIVE_USERNAME,
    HIVE_PASSWORD
)

cloud_client.tls_set()

cloud_client.on_connect = on_cloud_connect
cloud_client.on_message = on_cloud_message

cloud_client.connect(
    HIVE_BROKER,
    HIVE_PORT
)

cloud_client.loop_start()


# ==========================================
# CREATE LOCAL MQTT CLIENT
# ==========================================
local_client = mqtt.Client(
    callback_api_version=CallbackAPIVersion.VERSION2,
    client_id="hive_bridge_local",
    protocol=MQTTv5
)

local_client.on_connect = on_local_connect
local_client.on_message = on_local_message

local_client.connect(
    LOCAL_BROKER,
    LOCAL_PORT
)
print("Hive bridge is running...")

local_client.loop_forever()
