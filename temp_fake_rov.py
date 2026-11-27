import time
from pymavlink import mavutil

# Listen on 14550 for GCS packets and reply back to GCS
rov = mavutil.mavlink_connection("udpin:127.0.0.1:14550", source_system=1, source_component=1)
depth = 0.0

print("Fake ROV running... waiting for GCS on 127.0.0.1:14550")
while True:
    rov.recv_match(blocking=False)  # Captures GCS address automatically once GCS sends a heartbeat
    depth = round((depth + 0.5) % 10.0, 2)
    rov.mav.heartbeat_send(
        mavutil.mavlink.MAV_TYPE_SUBMARINE,
        mavutil.mavlink.MAV_AUTOPILOT_ARDUPILOTMEGA,
        mavutil.mavlink.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED | mavutil.mavlink.MAV_MODE_FLAG_SAFETY_ARMED,
        2,  # DEPTH_HOLD
        mavutil.mavlink.MAV_STATE_ACTIVE,
    )
    rov.mav.vfr_hud_send(0.0, 0.0, 180, 50, -depth, 0.0)
    time.sleep(1.0)
