# -------------------------------------------------------------------------------
#
#  X10mqtt Home Assistant Addon
#
#   This script allows for bridging between MQTT and X10.
#
#   It utilizes the 'heyu' command (https://heyu.org) for X10 control
#   and monitoring.
#
#   This was written and tested using a CM11a attached via a USB-to-Serial
#   adapter.  It may work with a CM17 Firecracker as well.
#
#   This does NOT support the USB devices like the SmartHome PowerLinc 1132B,
#   or the X10 CM15A.
#
#   Supports ON, OFF, DIM <1-22>, and BRIGHT <1-22> commands.
#
# -------------------------------------------------------------------------------


import paho.mqtt.client as mqtt
import re
import subprocess
import os
import threading
import time
from datetime import datetime

def log(msg):
  ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
  print(f"[{ts}] {msg}", flush=True)

try:
  broker = os.environ['MQTTBROKER']
except:
  log("Must define MQTT Broker in configuration!")
  exit(1)
  
try:
  port = int(os.environ['MQTTPORT'])
except:
  log("Must define MQTT port in configuration!")
  exit(1)
  
try:
  mqttuser = os.environ['MQTTUSER']
except:
  mqttuser = ""

try:
  mqttpass = os.environ['MQTTPASS']
except:
  mqttpass = ""

# rcvihc stores the house code from the monitor

rcvihc = ""

# cmdtopic for commands.  Housecode is appended.
# e.g. 'x10/cmd/A1' to command A1 device.
#
# Payload is "ON", "OFF", "DIM <1-22>" (or "DIM:<1-22>"), or "BRIGHT <1-22>" (or "BRIGHT:<1-22>")
#
# Defaults to 'x10/cmd' if not defined
#
try:
  cmdtopic = os.environ['MQTTCMDTOPIC']
except:
  cmdtopic = "x10/cmd"

#
# status topic is for status updates
#
# We set the payload to "ON" or "OFF" for status updates
# This was added to support X10 remote buttons in order to keep
# the switch/light state correct in Home Assistant.
#
try:
  stattopic = os.environ['MQTTSTATTOPIC']
except:
  stattopic = "x10/stat"

#
# Whether a CM17A is in use
#
if os.getenv('CM17') != None:
  cm17 = True
else:
  cm17 = False

#
# Lock to prevent concurrent heyu CLI calls colliding on the serial port
#
heyu_lock = threading.Lock()

#
# Periodic serial health check loop
# Runs 'heyu info' every 60s and exits so Home Assistant Watchdog can restart
# the add-on if the USB-to-Serial adapter becomes unresponsive.
#
def health_check_loop():
  while True:
    time.sleep(60)
    with heyu_lock:
      try:
        res = subprocess.run(["heyu", "info"], capture_output=True, text=True, timeout=8)
        if res.returncode != 0:
          err = (res.stderr or res.stdout).strip()
          log(f"Health check failed (rc={res.returncode}): {err} - exiting for Watchdog...")
          os._exit(1)
      except Exception as e:
        log(f"Health check timed out/errored ({e}) - exiting for Watchdog...")
        os._exit(1)

#
# Execute Heyu command
# cmd is one of:
#   ON - turn on housecode
#   OFF - Turn off housecode
#   DIM <1-22> / DIM:<1-22> - dim housecode by N steps
#   BRIGHT <1-22> / BRIGHT:<1-22> - brighten housecode by N steps
#
#
def execute(client, cmd, housecode):
  # For the CM11, send command to heyu as-is (ON, OFF, DIM, BRIGHT)
  # For the CM17, we need to change it to FON, FOFF, FDIM, or FBRIGHT.
  parts = re.split(r"[:\s]+", cmd.strip())
  action = parts[0].lower()
  level = parts[1] if len(parts) > 1 else None

  heyucmd = action
  if cm17:
    if action == "on":
      heyucmd = "fon"
    elif action == "off":
      heyucmd = "foff"
    elif action == "dim":
      heyucmd = "fdim"
    elif action == "bright":
      heyucmd = "fbright"

  args = ["heyu", heyucmd, housecode.lower()]
  if level is not None:
    args.append(level)

  with heyu_lock:
    try:
      result = subprocess.run(args, timeout=12)
    except subprocess.TimeoutExpired:
      log("Heyu timed out! Exiting so Watchdog restarts add-on...")
      os._exit(1)

    if result.returncode:
      log(f"Error running heyu (rc={result.returncode}) - exiting for Watchdog...")
      os._exit(1)

  stat_payload = "OFF" if action == "off" else "ON"
  log(f"Device Status Update: {stattopic}/{housecode.lower()} -> {stat_payload}")
  client.publish(stattopic+"/"+housecode.lower(), stat_payload, retain=True)
  return (result.returncode)

#
# Execute heyu monitor
# This is a long-lived process that monitors for X10 changes,
# like from a remote control.
#


def monitor():
    popen = subprocess.Popen(["heyu","monitor"], stdout=subprocess.PIPE, universal_newlines=True)
    for stdout_line in iter(popen.stdout.readline, ""):
        yield stdout_line
    popen.stdout.close()
    return_code = popen.wait()
    log(f"heyu monitor exited with code: {return_code}")


#
# The monitor lines are broken out into 2 lines for one event:
#   rcvi addr unit - Declares the full unit number
#   rcvi func - The function on that unit
#

#
# Monitor rcvi addr unit - save the unit address in a variable for later
#
# Argument:  housecode, which is the housecode involved.  This is captured from the regex in the main loop and passed.
#

def rcviaddr(housecode):
  global rcvihc
  # Store the received housecode for when rcvifunc is received
  rcvihc = housecode

#
# Monitor rcvi func - the function that was applied to the housecode
#
# This happens after the 'rcvi addr unit', so the housecode that is stored
# from that is what is used.
#
# Argument:  func, which is the function (On or Off).  This is captured from the regex in the main loop and passed.
#

def rcvifunc(client,func):
  global rcvihc
  if rcvihc:
   log(f"Remote status change, publishing stat update: {stattopic}/{rcvihc.lower()} is now {func.upper()}")
   client.publish(stattopic+"/"+rcvihc.lower(),func.upper(), retain=True)
   rcvihc = ""

#
# Define MQTT Connect Callback
#

def on_connect(client, userdata, flags, reason_code, properties):

  # Set up MQTT subscription
  if reason_code.is_failure:
    log(f"Error connecting to MQTT broker: {reason_code}")
  else:
    log(f"Connected to MQTT broker, result code: {reason_code}")
    client.subscribe(cmdtopic+"/+")

#
# Callback for MQTT message received
#

def on_message(client, userdata, message):

  # Determine the device from the topic
  # Topics are cmdtopic/dev, e.g. 'x10/cmd/A1'
  # So the last part is the device we want to control

  command = str(message.payload.decode('utf-8')).upper().strip()
  log(f"Received: {message.topic} {command}")
  topiclist = message.topic.split("/")

  # Get the homecode and convert it to upper case
  hc = topiclist[len(topiclist)-1].upper()


  # Check that everything is right
  hcpattern = re.compile("^[A-P][0-9]+$")
  dimpattern = re.compile(r"^(DIM|BRIGHT)[:\s]+([1-9]|1[0-9]|2[0-2])$")
  if (command in ["ON", "OFF"] or dimpattern.match(command)) and hcpattern.match(hc):
    log(f"Sending X10 command {command} to homecode {hc}")
    execute(client, command, hc)
  else:
    log("Invalid command or home code")

# ---------------------------
# Main program
# ---------------------------

# MQTT connect


log(f"Establishing MQTT to {broker} port {port}...")
client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
client.on_connect = on_connect
client.on_message = on_message

# Check if mqttuser or mqttpass is not blank
# If not, then configure the username and password

if mqttuser and mqttpass:
  log(f"(Using MQTT username {mqttuser})")
  client.username_pw_set(mqttuser,mqttpass)

try:
  client.connect(broker,port)
except:
  log("Connection failed. Make sure broker, port, and user is defined correctly")
  exit(1)

if cm17:
  log("CM17 is in use")

# Start the MQTT loop and background serial health check

log("Waiting for MQTT messages, monitoring for remote changes, and running 60s serial health checks")
client.loop_start()
threading.Thread(target=health_check_loop, daemon=True).start()

# We run 'heyu monitor' in the background to monitor for any X10 changes outside of us (e.g. X10 remotes)
# This way, we can send MQTT status changes if something does change.

# Regular expressions used to catch X10 updates, e.g. from X10 remotes

rercviaddr = re.compile(r"rcvi addr unit.+hu ([A-P][0-9]+)")
rercvifunc = re.compile(r"rcvi func.*(On|Off) :")


# Start the monitor process, which runs all the time.
# Catch any updates we care about so we can handle sending status updates via MQTT

for line in monitor():
  addrsearch = rercviaddr.search(line)
  funcsearch = rercvifunc.search(line)
  if addrsearch:
    rcviaddr(str(addrsearch.group(1)))
  if funcsearch:
    rcvifunc(client,str(funcsearch.group(1)))

log("Heyu monitor stopped (USB serial reset?). Exiting so Watchdog restarts add-on...")
os._exit(1)
