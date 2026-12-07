#!/usr/bin/env python3
"""Apply the bundled TI radar profile and report decoded data frames."""
import argparse
import pathlib
import time

import serial

from radar import Parser, configure

ROOT = pathlib.Path(__file__).resolve().parent


def stop_sensor(port):
    try:
        with serial.Serial(port, 115200, timeout=1) as cli:
            cli.write(b"sensorStop\n")
            response = cli.read_until(b"Done")
            if b"Done" in response:
                print("Radar stopped.")
            else:
                print("Warning: did not receive confirmation for sensorStop.")
    except serial.SerialException as exc:
        print(f"Warning: could not send sensorStop: {exc}")


def main():
    arg_parser = argparse.ArgumentParser(
        description="Configure a TI AWR68xx SDK 3.x OOB radar and test its UART data."
    )
    arg_parser.add_argument("--cli-port", required=True, help="TI command UART, e.g. COM3")
    arg_parser.add_argument("--data-port", required=True, help="TI data UART, e.g. COM4")
    arg_parser.add_argument(
        "--config", type=pathlib.Path, default=ROOT / "road_profile.cfg",
        help="Profile to send (defaults to the bundled road_profile.cfg)",
    )
    arg_parser.add_argument(
        "--baud", type=int, default=921600, help="Data UART baud rate (default: 921600)"
    )
    args = arg_parser.parse_args()

    if args.cli_port.casefold() == args.data_port.casefold():
        arg_parser.error("--cli-port and --data-port must be different serial ports")
    if not args.config.is_file():
        arg_parser.error(f"Config file not found: {args.config}")

    configured = False
    try:
        with serial.Serial(args.data_port, args.baud, timeout=0.2) as data:
            print(f"Listening on {args.data_port} at {args.baud} baud.")
            print(f"Sending {args.config} to the CLI port {args.cli_port}...")
            configure(args.cli_port, args.config)
            configured = True
            print("Configuration accepted. Waiting up to 15 seconds for valid frames.")

            decoder = Parser()
            deadline = time.monotonic() + 15
            frames = 0
            while True:
                chunk = data.read(8192)
                if chunk:
                    for frame in decoder.feed(chunk):
                        frames += 1
                        power = frame["range_power_mean"]
                        power_text = f"{power:.1f}" if power is not None else "not present"
                        print(
                            f"Frame {frame['frame']}: {len(frame['points'])} point(s); "
                            f"range-profile mean {power_text}"
                        )
                elif frames == 0 and time.monotonic() >= deadline:
                    print(
                        "ERROR: no valid radar frames received. Check the data COM port, "
                        "baud rate, USB connection, and compatible SDK 3.x OOB firmware. "
                        f"Rejected frames: {decoder.rejected}"
                    )
                    return 2
    except KeyboardInterrupt:
        print("\nStopping test.")
    except (OSError, RuntimeError, serial.SerialException) as exc:
        print(f"ERROR: {exc}")
        return 1
    finally:
        if configured:
            stop_sensor(args.cli_port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
