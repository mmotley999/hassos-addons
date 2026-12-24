#!/usr/bin/with-contenv bashio
set -e

HEYUCONFIG="/etc/heyu/x10.conf"

bashio::log.info "============================================================"
bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] X10 MQTT Gateway startup sequence initiated"
bashio::log.info "============================================================"

# Wait for Supervisor config API to become available (helpful during host boot)
for i in $(seq 1 10); do
  if SERIAL=$(bashio::config "serial_port" 2>/dev/null) && [ -n "${SERIAL}" ]; then
    break
  fi
  bashio::log.warning "[$(date '+%Y-%m-%d %H:%M:%S')] Waiting for Supervisor config API (attempt ${i}/10)..."
  sleep 3
done

# Wait until the serial device node is present
while [ ! -c "${SERIAL}" ]; do
  bashio::log.warning "[$(date '+%Y-%m-%d %H:%M:%S')] Serial device ${SERIAL} not found yet, waiting 10s..."
  sleep 10
done

# Generate basic X10 configuration file, only need TTY port
bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] Configuring Heyu on ${SERIAL}..."
echo -e "TTY\t\t  ${SERIAL}\n" > "${HEYUCONFIG}"

# Export environment variables for the main script
export MQTTBROKER=$(bashio::config "mqtt_host")
export MQTTPORT=$(bashio::config "mqtt_port")
export MQTTUSER=$(bashio::config "mqtt_user")
export MQTTPASS=$(bashio::config "mqtt_pass")
export MQTTCMDTOPIC=$(bashio::config "cmd_topic")
export MQTTSTATTOPIC=$(bashio::config "stat_topic")

# Export environment if CM17 is defined
if bashio::config.true "cm17_in_use" ; then
  bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] CM17 is enabled"
  export CM17="True"
else
  bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] CM11 is enabled"
fi

# Clean up stale lock/temp files before starting (important for Watchdog restarts)
rm -f /usr/local/var/lock/LCK..* /usr/local/var/tmp/heyu/*

# Start heyu engine
bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] Starting heyu engine..."
heyu engine

# Run main script (exec ensures container signals pass directly to Python)
bashio::log.info "[$(date '+%Y-%m-%d %H:%M:%S')] Launching x10mqtt.py..."
exec python3 -u /usr/local/bin/x10mqtt.py
