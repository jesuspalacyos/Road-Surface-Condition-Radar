#!/usr/bin/env python3
"""Small Windows GUI for testing a TI mmWave board with the bundled profile."""
import pathlib
import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import serial
from serial.tools import list_ports

from radar import Parser, configure

ROOT = pathlib.Path(__file__).resolve().parent


class BoardTestApp:
    def __init__(self, root):
        self.root = root
        self.root.title("TI Radar Board Test")
        self.root.minsize(580, 430)
        self.messages = queue.Queue()
        self.stop_event = threading.Event()
        self.worker = None
        self.closing = False

        self.cli_port = tk.StringVar()
        self.data_port = tk.StringVar()
        self.config_path = tk.StringVar(value=str(ROOT / "road_profile.cfg"))
        self.baud = tk.StringVar(value="921600")
        self.status = tk.StringVar(value="Select the board's CLI and DATA ports.")

        self._build_ui()
        self.refresh_ports()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._read_messages)

    def _build_ui(self):
        frame = ttk.Frame(self.root, padding=16)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        frame.columnconfigure(3, weight=0)
        frame.rowconfigure(5, weight=1)

        ttk.Label(frame, text="TI mmWave board test", font=("", 14, "bold")).grid(
            row=0, column=0, columnspan=4, sticky="w", pady=(0, 4)
        )
        ttk.Label(
            frame,
            text="Uses the bundled road_profile.cfg; requires compatible SDK 3.x OOB firmware.",
            wraplength=540,
        ).grid(row=1, column=0, columnspan=4, sticky="w", pady=(0, 12))

        ttk.Label(frame, text="CLI port").grid(row=2, column=0, sticky="w", padx=(0, 8))
        self.cli_combo = ttk.Combobox(frame, textvariable=self.cli_port)
        self.cli_combo.grid(row=2, column=1, sticky="ew", pady=3)
        self.refresh_button = ttk.Button(frame, text="Refresh ports", command=self.refresh_ports)
        self.refresh_button.grid(row=2, column=3, padx=(8, 0))

        ttk.Label(frame, text="DATA port").grid(row=3, column=0, sticky="w", padx=(0, 8))
        self.data_combo = ttk.Combobox(frame, textvariable=self.data_port)
        self.data_combo.grid(row=3, column=1, sticky="ew", pady=3)
        ttk.Label(frame, text="Data baud").grid(row=3, column=2, sticky="w", padx=(8, 4))
        self.baud_combo = ttk.Combobox(
            frame, textvariable=self.baud, values=("921600", "460800", "230400"), width=9
        )
        self.baud_combo.grid(row=3, column=3, sticky="e", pady=3)

        ttk.Label(frame, text="Profile").grid(row=4, column=0, sticky="w", padx=(0, 8))
        self.config_entry = ttk.Entry(frame, textvariable=self.config_path)
        self.config_entry.grid(row=4, column=1, sticky="ew", pady=3)
        self.browse_button = ttk.Button(frame, text="Browse...", command=self.browse_config)
        self.browse_button.grid(row=4, column=3, padx=(8, 0))

        controls = ttk.Frame(frame)
        controls.grid(row=5, column=0, columnspan=4, sticky="nsew", pady=(12, 4))
        controls.rowconfigure(1, weight=1)
        controls.columnconfigure(0, weight=1)
        self.status_label = ttk.Label(controls, textvariable=self.status)
        self.status_label.grid(row=0, column=0, sticky="w", pady=(0, 6))
        log_frame = ttk.Frame(controls)
        log_frame.grid(row=1, column=0, columnspan=2, sticky="nsew")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)
        self.log = tk.Text(log_frame, height=12, state="disabled", wrap="word")
        self.log.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        self.log.configure(yscrollcommand=scrollbar.set)

        self.start_button = ttk.Button(controls, text="Start test", command=self.start)
        self.start_button.grid(row=2, column=0, sticky="w", pady=(10, 0))
        self.stop_button = ttk.Button(
            controls, text="Stop radar", command=self.stop, state="disabled"
        )
        self.stop_button.grid(row=2, column=1, sticky="e", pady=(10, 0))

    def refresh_ports(self):
        try:
            ports = sorted(port.device for port in list_ports.comports())
        except OSError as exc:
            messagebox.showerror("Port scan failed", str(exc), parent=self.root)
            return
        self.cli_combo["values"] = ports
        self.data_combo["values"] = ports
        if not ports:
            self.status.set("No serial ports found. Connect the board and refresh.")

    def browse_config(self):
        filename = filedialog.askopenfilename(
            title="Choose radar profile",
            initialdir=str(ROOT),
            filetypes=(("Configuration files", "*.cfg"), ("All files", "*.*")),
            parent=self.root,
        )
        if filename:
            self.config_path.set(filename)

    def _append_log(self, text):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self):
        cli = self.cli_port.get().strip()
        data = self.data_port.get().strip()
        config = pathlib.Path(self.config_path.get().strip())
        try:
            data_baud = int(self.baud.get())
        except ValueError:
            messagebox.showerror(
                "Invalid baud rate", "Enter a numeric data baud rate.", parent=self.root
            )
            return
        if not cli or not data:
            messagebox.showerror(
                "Select ports", "Choose both CLI and DATA COM ports.", parent=self.root
            )
            return
        if cli.casefold() == data.casefold():
            messagebox.showerror(
                "Invalid ports", "CLI and DATA ports must be different.", parent=self.root
            )
            return
        if not config.is_file():
            messagebox.showerror("Profile not found", f"Cannot find {config}.", parent=self.root)
            return
        if data_baud <= 0:
            messagebox.showerror("Invalid baud rate", "Baud rate must be greater than zero.", parent=self.root)
            return

        self.stop_event.clear()
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.status.set("Starting test...")
        self._set_running(True)
        self.worker = threading.Thread(
            target=self._run_test, args=(cli, data, config, data_baud), daemon=True
        )
        self.worker.start()

    def stop(self):
        self.status.set("Stopping radar...")
        self.stop_event.set()
        self.stop_button.configure(state="disabled")

    def _run_test(self, cli, data_port, config, baud):
        configured = False
        result = "Test stopped."
        try:
            with serial.Serial(data_port, baud, timeout=0.2) as data:
                self.messages.put(("log", f"Listening on {data_port} at {baud} baud."))
                self.messages.put(("log", f"Sending {config.name} to CLI port {cli}..."))
                self.messages.put(("status", "Sending radar configuration..."))
                configure(cli, config)
                configured = True
                self.messages.put(("log", "Configuration accepted; waiting for valid frames."))
                self.messages.put(("status", "Receiving radar frames..."))

                decoder = Parser()
                deadline = time.monotonic() + 15
                frames = 0
                while not self.stop_event.is_set():
                    chunk = data.read(8192)
                    if chunk:
                        for frame in decoder.feed(chunk):
                            frames += 1
                            power = frame["range_power_mean"]
                            power_text = f"{power:.1f}" if power is not None else "not present"
                            self.messages.put(
                                (
                                    "log",
                                    f"Frame {frame['frame']}: {len(frame['points'])} point(s); "
                                    f"range-profile mean {power_text}",
                                )
                            )
                    if frames == 0 and time.monotonic() >= deadline:
                        result = "No valid radar frames received."
                        self.messages.put(
                            (
                                "log",
                                "Check the DATA port, baud rate, USB connection, and compatible "
                                f"SDK 3.x OOB firmware. Rejected frames: {decoder.rejected}",
                            )
                        )
                        break
        except (OSError, RuntimeError, serial.SerialException) as exc:
            result = f"Test failed: {exc}"
            self.messages.put(("log", result))
        finally:
            if configured:
                self._stop_sensor(cli)
            self.messages.put(("finished", result))

    def _stop_sensor(self, port):
        try:
            with serial.Serial(port, 115200, timeout=1) as cli:
                cli.write(b"sensorStop\n")
                if b"Done" in cli.read_until(b"Done"):
                    self.messages.put(("log", "Radar stopped."))
                else:
                    self.messages.put(("log", "Warning: no sensorStop confirmation received."))
        except (OSError, serial.SerialException) as exc:
            self.messages.put(("log", f"Warning: could not send sensorStop: {exc}"))

    def _set_running(self, running):
        state = "disabled" if running else "normal"
        for widget in (
            self.cli_combo,
            self.data_combo,
            self.baud_combo,
            self.config_entry,
            self.browse_button,
            self.refresh_button,
            self.start_button,
        ):
            widget.configure(state=state)
        self.stop_button.configure(state="normal" if running else "disabled")

    def _read_messages(self):
        try:
            while True:
                kind, text = self.messages.get_nowait()
                if kind == "log":
                    self._append_log(text)
                elif kind == "status":
                    self.status.set(text)
                elif kind == "finished":
                    self._finish_after_thread(text)
                    return
        except queue.Empty:
            pass
        self.root.after(100, self._read_messages)

    def _finish_after_thread(self, result):
        if self.worker and self.worker.is_alive():
            self.root.after(100, lambda: self._finish_after_thread(result))
        elif self.closing:
            self.root.destroy()
        else:
            self.status.set(result)
            self._set_running(False)

    def close(self):
        self.closing = True
        if self.worker and self.worker.is_alive():
            self.stop_event.set()
            self.status.set("Stopping radar before closing...")
        else:
            self.root.destroy()


def main():
    root = tk.Tk()
    BoardTestApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
