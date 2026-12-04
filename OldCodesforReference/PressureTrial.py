
import serial
import time

# ==============================
# Controller configuration
# ==============================

PORT = "COM6"       # Change to your serial port
BAUDRATE = 9600
TARGET_POSITION = 45.0  # Percent open

def send_command(ser, command):
    """Send a command and return the controller response."""

    ser.reset_input_buffer()

    print(f">> {command}")
    ser.write((command + "\r\n").encode("ascii"))
    ser.flush()

    response = ser.read_until(b"\n").decode(
        "ascii", errors="replace"
    ).strip()

    print(f"<< {response}")
    return response


def main():

    try:
        with serial.Serial(
            port=PORT,
            baudrate=BAUDRATE,
            bytesize=serial.EIGHTBITS,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            timeout=2
        ) as ser:

            print("\nConnected to Nor-Cal APC\n")

            time.sleep(0.5)

            # 1. Read chamber pressure
            pressure = send_command(ser, "R5")

            # 2. Read current valve position
            position = send_command(ser, "R6")

            print("\nCurrent readings:")
            print(f"Pressure: {pressure}")
            print(f"Position: {position}")

            # 3. Confirm movement
            confirm = input(
                "\nMove valve to 45% open? (y/n): "
            )

            if confirm.lower() != "y":
                print("Test cancelled.")
                return

            # 4. Command valve position
            send_command(
                ser,
                f"V{TARGET_POSITION:.2f}"
            )

            # Allow time for movement
            time.sleep(3)

            # 5. Verify new position
            new_position = send_command(ser, "R6")

            print("\nTest complete!")
            print(f"New valve position: {new_position}")

    except serial.SerialException as e:
        print(f"Serial communication error: {e}")


if __name__ == "__main__":
    main()
