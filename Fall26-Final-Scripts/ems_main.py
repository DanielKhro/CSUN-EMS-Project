
import tkinter as tk
import sys
import paho.mqtt.client as mqtt
import json
import board
import busio
import time
from gpiozero import LED, Button
from datetime import datetime
import pandas as pd
from adafruit_ads1x15.ads1115 import ADS1115
from adafruit_ads1x15.analog_in import AnalogIn
from paho.mqtt.client import CallbackAPIVersion

import openpyxl

import threading

# Emergency button on Pin 4
EMERGENCY_PIN = 4

emergency_button = Button(EMERGENCY_PIN,pull_up=False,bounce_time=0.1)

last_mode = 0  # Default to Grid Mode

em_mode = 0

# Emergency Mode Function
def emergency_mode():
    global last_mode, em_mode
    print("Grid Power Lost! Switching to Emergency Mode.")
    em_mode = 1

# Restore Power Function
def restore_power():
    global last_mode, em_mode
    # print("Grid Power Restored. Returning to Last Mode.")
    em_mode = 0

button_state = False

def emergency_monitor():
    global button_state
    while True:
        if button_state:
            emergency_mode()
        else:
            restore_power()
        time.sleep(0.1)

def button_pressed():
    global button_state
    button_state = True
    print(f"Button Pressed")

def button_released():
    global button_state
    button_state = False
    print(f"Button Released")

# Configuration
broker = "127.0.0.1"
port = 1883

# Acquire initial current time to be used in relay control parameters
present_time = datetime.now()
present_hour = present_time.hour
present_minute = present_time.minute


def update_time():
    global present_time, present_hour, present_minute
    present_time = datetime.now()
    present_hour = present_time.hour
    present_minute = present_time.minute

volt_grid = 0
curr_grid = 0
pf_load = 0
pw_load = 0
volt_load = 0
curr_load = 0
pw_threshold = 700
pw_grid = 0
pf_grid = 0 # power factor
soc = 50  # Initial SOC value, will be updated from MQTT

# Variable to later be setup to contain the value that is passed from the blynk relay control template
# default to 0 for auto mode, 1 = battery power, 2 = grid power
# Safe startup fallback: Grid until the bridge forwards a prediction.
# Prediction messages continue to replace this value during Auto operation.
relay_mode = 2
selected_control_mode = "auto"  # Updated by the bridge for local display

# MQTT Callback for message receipt
def on_message(client, userdata, message):
    global soc, pf_grid, pw_grid, volt_grid, curr_grid, pf_load, pw_load, volt_load, curr_load, relay_mode, selected_control_mode
    if message.topic == "ems/status/selected_mode":
        selected_control_mode = message.payload.decode("utf-8").strip().lower()
        return
    update_time()
    payload = message.payload.decode("utf-8")
    data = json.loads(payload)
    soc = data.get("SOC", soc)
    relay_mode = data.get("mode", relay_mode)
    pf_grid = data.get("Grid powerFactor", pf_grid)
    pw_grid = data.get("Grid power", pw_grid)
    volt_grid = data.get("Grid voltage", volt_grid)
    curr_grid = data.get("Grid amperage", curr_grid)
    pf_load = data.get("Load powerFactor", pf_load)
    pw_load = data.get("Load power", pw_load)
    volt_load = data.get("Load voltage", volt_load)
    curr_load = data.get("Load amperage", curr_load)
    print(f"Updated DATA from MQTT: SOC:{soc}%, Grid PF:{pf_grid}, Grid Pw:{pw_grid}W, Load PF:{pf_load}, Load "
          f"Pw:{pw_load}W, Present Minute:{present_minute}, Relay Mode = {relay_mode}")

# MQTT Callback for publish
def on_publish(client, userdata, mid, reason_code, properties):
    print(f"mqtt published, message id: {mid}")
    pass

# Specify the MQTT callback API version and create the client instance
client = mqtt.Client(
    callback_api_version=CallbackAPIVersion.VERSION2,
    client_id="battery_reader"
)

client.on_publish = on_publish  # Assign the callback for publish
client.on_message = on_message  # Assign the callback for message receipt

client.connect(broker, port)

topics = [
    ("solar/battery/status",0),
    ("pzem/#",0),
    ("relay___mode/mode_select",0),
    ("emergency/#",0),
    ("ems/status/selected_mode",1)
]

client.subscribe(topics)
client.loop_start()  # Start the MQTT loop

# GPIO setup for relays using gpiozero
relay1 = LED(5)
relay2 = LED(6)
relay3 = LED(13)

relay4 = LED(17)
relay5 = LED(22)
relay6 = LED(27)

# Ensure relays are off initially
relay1.off()
relay2.off()
relay3.off()

# Define your sensor's calibration factor (0.333V per 5A)
sensor_output_voltage_per_current = 0.333  # Voltage output for 5A
sensor_calibration_factor = 5  # Current scaling [not used?!]

# Publish the commanded power source only when it changes.
last_reported_mode = None


def publish_current_mode():
    global last_reported_mode

    # In this EMS, ON selects Battery and OFF selects Grid.
    current_mode = "battery" if relay1.is_active else "grid"
    if current_mode != last_reported_mode:
        payload = json.dumps({"mode": current_mode})
        result = client.publish("ems/status/current_mode", payload, qos=1, retain=True)
        if result.rc == mqtt.MQTT_ERR_SUCCESS:
            last_reported_mode = current_mode
            print(f"Current EMS mode: {current_mode}")
        else:
            print(f"Error publishing current EMS mode: {result.rc}")


def relays_on():
    relay2.on()
    relay3.on()
    time.sleep(0.25)
    relay1.on()

def relays_off():
    relay2.off()
    relay3.off()
    time.sleep(0.25)
    relay1.off()

# Function to control relays based on SOC and load
def control_relays(soc, present_minute, relay_mode, em_mode, pw_load):
    print(f"Relay Mode == {relay_mode}")
    if em_mode == 0:
        if relay_mode != 1 and relay_mode != 2:
            print(f"CURRENTLY IN AUTO MODE")
            if pw_load < pw_threshold:
                if soc > 20 and present_minute > 6:
                    relays_on()
                else:
                    # charge battery from midnight to 6am (switch present_minute to present_hour)
                    if soc != 100 and present_minute < 6:
                        relays_off()
                    # switch to battery when at 100% to avoid over charging
                    elif soc == 100 and present_minute < 6:
                        relays_on()
                    # redundant elif to ensure system is switched to battery during normal hours when over 80%
                    elif soc > 80 and present_minute > 6:
                        relays_on()
                    # charge battery when below 20%
                    elif soc < 20:
                        relays_off()
            else:
                relays_on()
        elif relay_mode == 1:
            print(f"CURRENTLY IN BATTERY MODE")
            relays_on()
        elif relay_mode == 2:
            print(f"CURRENTLY IN GRID MODE")
            relays_off()
    else:
        relays_off()

    # Report the source selected by the relay-control logic.
    publish_current_mode()

    # Display the currently commanded power source.
    current_mode_label.config(
        text=f"Current Mode: {'Battery' if relay1.is_active else 'Grid'}"
    )

    # Update labels
    relay1_label.config(text=f"Relay 1: {'ON' if relay1.is_active else 'OFF'}")
    relay2_label.config(text=f"Relay 2: {'ON' if relay2.is_active else 'OFF'}")
    relay3_label.config(text=f"Relay 3: {'ON' if relay3.is_active else 'OFF'}")

# Function to read values, update the labels, and control relays in the Tkinter window
def update_readings():
    # Get the current timestamp
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # Log the data to DataFrame (you can optionally save data periodically)
    new_row = {
        "Timestamp": timestamp,
        "Grid Power Factor": pf_grid,
        "Grid Power (W)": pw_grid,
        "Grid Voltage (V)": volt_grid,
        "Grid Current (A)": curr_grid,
        "Load Power Factor": pf_load,
        "Load Power (W)": pw_load,
        "Load Voltage (V)": volt_load,
        "Load Current (A)": curr_load,
        "SOC (%)": soc,
        "Relay 1": "ON" if relay1.is_active else "OFF",
        "Relay 2": "ON" if relay2.is_active else "OFF",
        "Relay 3": "ON" if relay3.is_active else "OFF"
    }

    df.loc[len(df)] = new_row  # Append the new row to the DataFrame

    # Save DataFrame to Excel file (overwrite or append)
    df.to_excel(output_file, index=False)

    # Update the labels
    pf_grid_label.config(text=f"Grid PF: {pf_grid:.4f}")
    pw_grid_label.config(text=f"Grid Power: {pw_grid:.2f} W")
    volt_grid_label.config(text=f"Grid Voltage: {volt_grid:.1f} V")
    curr_grid_label.config(text=f"Grid Current: {curr_grid:.2f} A")
    soc_label.config(text=f"SOC: {soc}%")
    pf_load_label.config(text=f"Load PF: {pf_load:.4f}")
    pw_load_label.config(text=f"Load Power: {pw_load:.2f} W")
    volt_load_label.config(text=f"Load Voltage: {volt_load:.1f} V")
    curr_load_label.config(text=f"Load Current: {curr_load:.2f} A")

    # Control relays based on SOC and load
    control_relays(soc, present_minute, relay_mode, em_mode, pw_load)

    # Schedule the next update in 5 seconds
    window.after(5000, update_readings)

# Function to dynamically update the font size based on the window size
def update_font_size(event=None):
    # Set a minimum font size of 12, and scale it with window width
    new_font_size = max(12, int(window.winfo_width() / 40))
    font = ("Helvetica", new_font_size)

    # Apply the updated font to all labels
    current_mode_label.config(font=font)
    mode_label.config(font=font)
    pf_grid_label.config(font=font)
    pw_grid_label.config(font=font)
    volt_grid_label.config(font=font)
    curr_grid_label.config(font=font)
    soc_label.config(font=font)
    pf_load_label.config(font=font)
    pw_load_label.config(font=font)
    volt_load_label.config(font=font)
    curr_load_label.config(font=font)
    relay1_label.config(font=font)
    relay2_label.config(font=font)
    relay3_label.config(font=font)

# Function to exit fullscreen mode
def exit_fullscreen(event=None):
    window.attributes("-fullscreen", False)

# Attach Event Listeners (Detects Grid Power Loss)
emergency_button.when_released = button_released
emergency_button.when_pressed = button_pressed

# Tkinter window setup
window = tk.Tk()
window.title("Energy Management System Status")
window.attributes("-fullscreen", True)
window.bind("<Escape>", exit_fullscreen)  # Bind Escape key to exit fullscreen
window.bind("<Configure>", update_font_size)  # Bind resize event to adjust font size

# Scrollable full-screen monitoring area. Keep the original control logic unchanged.
scroll_canvas = tk.Canvas(window, highlightthickness=0)
scrollbar = tk.Scrollbar(window, orient="vertical", command=scroll_canvas.yview, width=22)
scroll_canvas.configure(yscrollcommand=scrollbar.set)
scrollbar.pack(side="right", fill="y")
scroll_canvas.pack(side="left", fill="both", expand=True)
content_frame = tk.Frame(scroll_canvas)
content_window = scroll_canvas.create_window((0, 0), window=content_frame, anchor="nw")

def update_scroll_region(event=None):
    scroll_canvas.configure(scrollregion=scroll_canvas.bbox("all"))

def resize_scroll_content(event):
    scroll_canvas.itemconfigure(content_window, width=event.width)

content_frame.bind("<Configure>", update_scroll_region)
scroll_canvas.bind("<Configure>", resize_scroll_content)

def scroll_with_wheel(event):
    if event.num == 4:
        scroll_canvas.yview_scroll(-2, "units")
    elif event.num == 5:
        scroll_canvas.yview_scroll(2, "units")
    elif event.delta:
        scroll_canvas.yview_scroll(-int(event.delta / 120) or (-1 if event.delta > 0 else 1), "units")

window.bind_all("<MouseWheel>", scroll_with_wheel)
window.bind_all("<Button-4>", scroll_with_wheel)
window.bind_all("<Button-5>", scroll_with_wheel)

# Finger-drag scrolling on the measurement labels and empty canvas.
_touch_y = None

def touch_start(event):
    global _touch_y
    _touch_y = event.y_root

def touch_drag(event):
    global _touch_y
    if _touch_y is not None:
        delta = _touch_y - event.y_root
        scroll_canvas.yview_scroll(int(delta / 12), "units")
        _touch_y = event.y_root

def touch_end(event):
    global _touch_y
    _touch_y = None

# Labels for display
current_mode_label = tk.Label(content_frame, text="Current Mode: Grid", font=("Helvetica", 18, "bold"))
current_mode_label.pack(pady=7)

# Local mode selection uses the same MQTT bridge arbitration as Flutter.
# Do not set relay_mode directly: that would bypass manual override priority.
def request_local_mode():
    requested = selected_mode_var.get()
    result = client.publish("ems/control/local_mode", requested, qos=1)
    if result.rc != mqtt.MQTT_ERR_SUCCESS:
        print(f"Failed to request local mode {requested}: {result.rc}")
    else:
        print(f"Local mode requested: {requested}")

mode_label = tk.Label(content_frame, text="Control Mode", font=("Helvetica", 14))
mode_label.pack(pady=(4, 0))
selected_mode_var = tk.StringVar(value="auto")
mode_frame = tk.Frame(content_frame)
mode_frame.pack(pady=4)
for mode_name in ("auto", "grid", "battery"):
    tk.Radiobutton(
        mode_frame,
        text=mode_name.capitalize(),
        variable=selected_mode_var,
        value=mode_name,
        indicatoron=False,
        command=request_local_mode,
        font=("Helvetica", 20, "bold"),
        width=10,
        padx=16,
        pady=14,
        selectcolor="#8bd69b"
    ).pack(side="left", padx=6)


pf_grid_label = tk.Label(content_frame, text="Grid PF: ", font=("Helvetica", 14))
pf_grid_label.pack(pady=7)

pw_grid_label = tk.Label(content_frame, text="Grid Power: ", font=("Helvetica", 14))
pw_grid_label.pack(pady=7)

volt_grid_label = tk.Label(content_frame, text="Grid Voltage: ", font=("Helvetica", 14))
volt_grid_label.pack(pady=7)

curr_grid_label = tk.Label(content_frame, text="Grid Current: ", font=("Helvetica", 14))
curr_grid_label.pack(pady=7)

soc_label = tk.Label(content_frame, text=f"SOC: {soc}% ", font=("Helvetica", 14))
soc_label.pack(pady=7)

pf_load_label = tk.Label(content_frame, text="Load PF: ", font=("Helvetica", 14))
pf_load_label.pack(pady=7)

pw_load_label = tk.Label(content_frame, text="Load Power: ", font=("Helvetica", 14))
pw_load_label.pack(pady=7)

volt_load_label = tk.Label(content_frame, text="Load Voltage: ", font=("Helvetica", 14))
volt_load_label.pack(pady=7)

curr_load_label = tk.Label(content_frame, text="Load Current: ", font=("Helvetica", 14))
curr_load_label.pack(pady=7)

relay1_label = tk.Label(content_frame, text="Relay 1: OFF", font=("Helvetica", 14))
relay1_label.pack(pady=7)

relay2_label = tk.Label(content_frame, text="Relay 2: OFF", font=("Helvetica", 14))
relay2_label.pack(pady=7)

relay3_label = tk.Label(content_frame, text="Relay 3: OFF", font=("Helvetica", 14))
relay3_label.pack(pady=7)

# Touch scrolling on labels (buttons keep their normal tap behavior).
for widget in (current_mode_label, mode_label, pf_grid_label,
               pw_grid_label, volt_grid_label, curr_grid_label,
               soc_label, pf_load_label, pw_load_label,
               volt_load_label, curr_load_label, relay1_label,
               relay2_label, relay3_label, scroll_canvas):
    widget.bind("<ButtonPress-1>", touch_start)
    widget.bind("<B1-Motion>", touch_drag)
    widget.bind("<ButtonRelease-1>", touch_end)

# DataFrame for logging
columns = [
    "Timestamp",
    "Grid Power Factor",
    "Grid Power (W)",
    "Grid Voltage (V)",
    "Grid Current (A)",
    "Load Power Factor",
    "Load Power (W)",
    "Load Voltage (V)",
    "Load Current (A)",
    "SOC (%)",
    "Relay 1",
    "Relay 2",
    "Relay 3"
]

df = pd.DataFrame(columns=columns)


# Output file path for Excel
output_file = "power_readings.xlsx"

# Start reading and updating
update_readings()

button_thread = threading.Thread(target=emergency_monitor, daemon=True)
button_thread.start()

# Start the Tkinter event loop
try:
    window.mainloop()

except KeyboardInterrupt:
    print("Process interrupted by user.")

finally:
    client.loop_stop()
    client.disconnect()
