# Navigation V3 — Camera + Ultrasonic Reference Policy

V3 is an independent camera/ultrasonic policy and does not import or call the V1 local planner or the V2 neural policy. The shared `NavigationRouter` adds only the V1/V3 mission-level sequence after obstacle avoidance: front-mounted sensor clear, 30 cm estimated body clearance, opposite steering path return, then a latched motor STOP. V2 bypasses this shared state machine and returns its planner output unchanged.

## External references

- AutoRCCar (`BSD-2-Clause`): <https://github.com/hamuchiwa/AutoRCCar>
  - `computer/rc_driver.py`: camera chooses discrete steering while ultrasonic distance has higher-priority collision control.
  - `raspberryPi/ultrasonic_client.py`: Pi sends HC-SR04 measurements separately from the camera stream.
- SunFounder PiCar-X (`GPL-2.0`): <https://github.com/sunfounder/picar-x/blob/2.1.x/example/4.avoiding_obstacles.py>
  - `>= 40 cm`: forward, `20–40 cm`: turn, `< 20 cm`: reverse.
  - V3 reimplements the decision structure; GPL source is not copied.
- RaspberryCar (`MIT`): <https://github.com/Mingrui-Yu/RaspberryCar>
  - `PythonCode/ultrasound.py`: weighted range filter using `0.8 × current + 0.2 × previous`.

## V3 behavior

The ultrasonic sensor is mounted at the robot's front face. There is no chassis offset added to or subtracted from the raw measurement. A `0 cm` reading means the robot's front face is touching the obstacle.

```text
invalid camera contract                    -> STOP
NaN/Inf/negative ultrasonic value          -> STOP
raw front distance <= 2 cm                 -> STOP once, then BACKWARD at 0.20 for 2 seconds, STOP, avoid again
filtered distance > 2 cm and < 30 cm       -> turn toward camera's freer side (steering ±0.85)
filtered distance >= 30 cm                 -> camera LEFT/FORWARD/RIGHT
avoidance target gone + distance >= 30 cm  -> continue straight for estimated 30 cm body clearance
30 cm body clearance complete              -> counter-steer toward the original path
counter-steer duration complete             -> STOP and hold until reset/new mission
```

V3 movement throttle profile:

```text
camera FORWARD     0.40
camera LEFT/RIGHT  0.35
ultrasonic AVOID   0.30
body-clearance FORWARD         fixed throttle 0.40 profile (calibrated 0.10 m/s)
path recovery counter-steer    full recorded avoidance-turn duration
recovery-complete STOP          0.00, latched until reset/new mission
contact BACKWARD                0.20 for 2 seconds
STOP                            0.00
```

`CameraUltrasonicPolicyV3` receives only the V3-owned `CameraDecisionV3` contract. It does not receive V1/V2 risk fields or apply their confidence thresholds. `CameraUltrasonicPlannerV3` is an integration adapter that translates the application's **unfused Depth Anything** left/center/right camera scores and validity flag into the independent V3 contract. YOLO still runs for annotated monitoring and object/event recording, but its labels, boxes, and risk values never alter V3 steering or throttle.

Camera steering uses the largest of the left, center, and right unfused Depth free-space scores as a discrete direction, matching AutoRCCar's discrete camera command pattern. If the center score is within `0.03` of the best score, V3 prefers `FORWARD` instead of introducing a left-biased tie. Once 2–30 cm avoidance begins, the selected left/right direction is locked until the obstacle disappears so the changing camera view during a turn cannot flip the maneuver. The front ultrasonic channel overrides camera steering only for the `<=2 cm` contact recovery sequence. Above 2 cm and below 30 cm, V3 keeps moving at bounded avoidance speed toward the locked freer side instead of issuing an emergency stop. The `0.8/0.2` range filter stabilizes the 30 cm transition. Once both camera and ultrasonic inputs report clear, the shared V1/V3 mission-level sequence uses a fixed calibrated clearance command (`throttle=0.40`, corresponding to 0.10 m/s on the target robot) for 3 seconds to estimate 30 cm of additional travel, then counter-steers for the full recorded avoidance-turn duration before emitting and latching STOP. This is command-time estimation because the robot has no wheel encoder; the throttle-to-speed mapping must be physically calibrated before relying on the distance.

## Contact reverse

The deployed H-bridge and IN-pin motor driver support reverse direction. At `<=2 cm`, V3 emits one normal STOP control cycle—not an emergency-stop latch—then a dedicated `BACKWARD` command at `0.20` throttle for 2 seconds, STOPs once, and resumes camera-directed avoidance. Because there is no wheel encoder, 2 seconds is only the current approximation for the requested 20 cm retreat; physical distance must be calibrated on the robot. No motor is actuated by tests or deployment verification.
