#vibe coded
#coded with gemini
#low human input


import time
import board
import digitalio
import touchio
import rotaryio
import analogio
import neopixel
import usb_hid
from adafruit_hid.keyboard import Keyboard
from adafruit_hid.keycode import Keycode
from adafruit_hid.consumer_control import ConsumerControl
from adafruit_hid.consumer_control_code import ConsumerControlCode

# =====================================================================
# CONFIGURATION & MAPPINGS (Edit these to customize your macropad)
# =====================================================================

# Capacitive touch sensitivity:
# Higher percentage = requires a stronger/closer touch to trigger.
# Typical range: 0.03 (3%, very sensitive) to 0.15 (15%, less sensitive).
TOUCH_THRESHOLD_RATIO = 0.06
TOUCH_MIN_DELTA = 150          # Minimum raw count increase above baseline
DEBOUNCE_SECONDS = 0.03        # Debounce time for touch pads and push switches

# TOUCH1 - TOUCH7 (GP1 - GP7) -> 7 key mappings
TOUCH_KEY_MAP = [
    Keycode.A,  # TOUCH1 (GP1)
    Keycode.S,  # TOUCH2 (GP2)
    Keycode.D,  # TOUCH3 (GP3)
    Keycode.F,  # TOUCH4 (GP4)
    Keycode.J,  # TOUCH5 (GP5)
    Keycode.K,  # TOUCH6 (GP6)
    Keycode.L,  # TOUCH7 (GP7)
]

# SW1 - SW3 (RX, TX, GP13) -> 3 push switch mappings
SWITCH_KEY_MAP = [
    Keycode.SPACE,      # SW1 (RX)
    Keycode.ENTER,      # SW2 (TX)
    Keycode.BACKSPACE,  # SW3 (GP13)
]

# Rotary Encoder (SW4: ENC1_A=GP8, ENC1_B=GP9) -> Consumer Control actions
ENC_CW_ACTION = ConsumerControlCode.VOLUME_INCREMENT
ENC_CCW_ACTION = ConsumerControlCode.VOLUME_DECREMENT
ENC_STEPS_PER_DETENT = 1  # Increase to 2 or 4 if your encoder fires multiple counts per click

# Sliders (RV1=GP10, RV2=GP11) -> LED brightness & color hue
LED_PIN_NAME = "GP12"
NUM_LEDS = 3
LED_BPP = 3  # Set to 4 if using 4-channel RGBW SK6812MINI-E LEDs
SLIDER_SMOOTHING = 0.25       # 0.0 (frozen) to 1.0 (instant); smooths ADC jitter
SLIDER_CHANGE_THRESHOLD = 0.01  # Minimum normalized change (0.0 - 1.0) before updating LEDs

# =====================================================================
# HELPER FUNCTIONS
# =====================================================================

def get_pin(pin_name):
    """Resolve a pin attribute on `board` cleanly."""
    if hasattr(board, pin_name):
        return getattr(board, pin_name)
    raise AttributeError(f"Pin '{pin_name}' not found on this CircuitPython board.")


def hsv_to_rgb(hue, sat=1.0, val=1.0):
    """Convert HSV (each in 0.0..1.0) to an (R, G, B) tuple in 0..255."""
    hue = hue % 1.0
    i = int(hue * 6.0)
    f = (hue * 6.0) - i
    p = val * (1.0 - sat)
    q = val * (1.0 - f * sat)
    t = val * (1.0 - (1.0 - f) * sat)
    sector = i % 6

    if sector == 0:
        r, g, b = val, t, p
    elif sector == 1:
        r, g, b = q, val, p
    elif sector == 2:
        r, g, b = p, val, t
    elif sector == 3:
        r, g, b = p, q, val
    elif sector == 4:
        r, g, b = t, p, val
    else:
        r, g, b = val, p, q

    return int(r * 255), int(g * 255), int(b * 255)


def normalize_adc(raw_16bit):
    """Convert 16-bit CircuitPython AnalogIn value (0..65535) to 0.0..1.0."""
    return max(0.0, min(1.0, raw_16bit / 65535.0))


# =====================================================================
# HARDWARE INITIALIZATION
# =====================================================================

# USB HID devices
kbd = Keyboard(usb_hid.devices)
cc = ConsumerControl(usb_hid.devices)

# Capacitive touch pads: TOUCH1..TOUCH7 on GP1..GP7
touch_pin_names = ["GP1", "GP2", "GP3", "GP4", "GP5", "GP6", "GP7"]
touch_pads = []
touch_debounced_state = []
touch_last_raw_pressed = []
touch_last_change_time = []

now = time.monotonic()
# Brief settle delay before sampling capacitive touch baseline
time.sleep(0.25)

for pin_name in touch_pin_names:
    pad = touchio.TouchIn(get_pin(pin_name))
    baseline = pad.raw_value
    delta = max(TOUCH_MIN_DELTA, int(baseline * TOUCH_THRESHOLD_RATIO))
    pad.threshold = baseline + delta

    touch_pads.append(pad)
    touch_debounced_state.append(False)
    touch_last_raw_pressed.append(False)
    touch_last_change_time.append(now)

# Push switches: SW1=RX, SW2=TX, SW3=GP13 (active-low to GND with internal pull-up)
switch_pin_names = ["RX", "TX", "GP13"]
switches = []
switch_debounced_pressed = []
switch_last_raw_pressed = []
switch_last_change_time = []

for pin_name in switch_pin_names:
    sw = digitalio.DigitalInOut(get_pin(pin_name))
    sw.direction = digitalio.Direction.INPUT
    sw.pull = digitalio.Pull.UP

    raw_pressed = not sw.value  # Active-low
    switches.append(sw)
    switch_debounced_pressed.append(raw_pressed)
    switch_last_raw_pressed.append(raw_pressed)
    switch_last_change_time.append(now)

# Rotary encoder: SW4 (ENC1_A=GP8, ENC1_B=GP9)
encoder = rotaryio.IncrementalEncoder(get_pin("GP8"), get_pin("GP9"), divisor=ENC_STEPS_PER_DETENT)
last_enc_pos = encoder.position

# Slide potentiometers: RV1=GP10 (brightness), RV2=GP11 (hue)
slider_brightness_adc = analogio.AnalogIn(get_pin("GP10"))
slider_hue_adc = analogio.AnalogIn(get_pin("GP11"))

brightness_val = normalize_adc(slider_brightness_adc.value)
hue_val = normalize_adc(slider_hue_adc.value)
last_applied_brightness = -1.0
last_applied_hue = -1.0

# RGB LEDs: D1..D3 SK6812MINI-E on GP12
# Keep NeoPixel auto_write=False and set global brightness=1.0 so slider controls
# color brightness directly without compounding scaling artifacts.
pixels = neopixel.NeoPixel(
    get_pin(LED_PIN_NAME),
    NUM_LEDS,
    bpp=LED_BPP,
    brightness=1.0,
    auto_write=False,
)


def update_leds(brightness, hue):
    r, g, b = hsv_to_rgb(hue=hue, sat=1.0, val=brightness)
    if LED_BPP == 4:
        pixels.fill((r, g, b, 0))
    else:
        pixels.fill((r, g, b))
    pixels.show()


update_leds(brightness_val, hue_val)

# =====================================================================
# MAIN LOOP
# =====================================================================

while True:
    now = time.monotonic()

    # 1. Poll capacitive touch pads (single trigger per press, no hold spam)
    for i, pad in enumerate(touch_pads):
        raw_touched = pad.value

        if raw_touched != touch_last_raw_pressed[i]:
            touch_last_raw_pressed[i] = raw_touched
            touch_last_change_time[i] = now

        if (now - touch_last_change_time[i]) >= DEBOUNCE_SECONDS:
            if raw_touched != touch_debounced_state[i]:
                touch_debounced_state[i] = raw_touched
                if raw_touched:
                    kbd.send(TOUCH_KEY_MAP[i])

    # 2. Poll push switches (active-low, single trigger per press, no hold spam)
    for i, sw in enumerate(switches):
        raw_pressed = not sw.value

        if raw_pressed != switch_last_raw_pressed[i]:
            switch_last_raw_pressed[i] = raw_pressed
            switch_last_change_time[i] = now

        if (now - switch_last_change_time[i]) >= DEBOUNCE_SECONDS:
            if raw_pressed != switch_debounced_pressed[i]:
                switch_debounced_pressed[i] = raw_pressed
                if raw_pressed:
                    kbd.send(SWITCH_KEY_MAP[i])

    # 3. Poll rotary encoder
    current_enc_pos = encoder.position
    enc_delta = current_enc_pos - last_enc_pos
    if enc_delta != 0:
        step_dir = 1 if enc_delta > 0 else -1
        for _ in range(abs(enc_delta)):
            cc.send(ENC_CW_ACTION if step_dir > 0 else ENC_CCW_ACTION)
        last_enc_pos = current_enc_pos

    # 4. Poll slide potentiometers (RV1 -> brightness, RV2 -> hue)
    target_brightness = normalize_adc(slider_brightness_adc.value)
    target_hue = normalize_adc(slider_hue_adc.value)

    brightness_val += SLIDER_SMOOTHING * (target_brightness - brightness_val)
    hue_val += SLIDER_SMOOTHING * (target_hue - hue_val)

    if (
        abs(brightness_val - last_applied_brightness) >= SLIDER_CHANGE_THRESHOLD
        or abs(hue_val - last_applied_hue) >= SLIDER_CHANGE_THRESHOLD
    ):
        update_leds(brightness_val, hue_val)
        last_applied_brightness = brightness_val
        last_applied_hue = hue_val

    time.sleep(0.005)
