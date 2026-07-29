#!/usr/bin/env python3
# NSMBW Sprite Scanner
# Scans New Super Mario Bros. Wii .arc level archives for specific sprite IDs.
# Outputs a list of levels and areas that contain the target sprites.
#
# How the file format works:
#   - Each level is an .arc file (U8 archive, Nintendo's Wii archive format).
#   - Inside the archive is a "course" folder containing courseX.bin files
#     (one per "area" / sub-level) and bgdat layer files.
#   - courseX.bin starts with a block table: 14 entries, each 8 bytes
#     (big-endian uint32 offset + uint32 length). Block 8 (index 7)
#     contains sprite data.
#   - Each sprite is 16 bytes: type (uint16), x (uint16), y (uint16),
#     8 bytes of sprite-specific settings, then 2 filler bytes, ending
#     with 0xFFFFFFFF as a terminator.
#
# Dependencies (standard library):
#   - Python 3.10+, tkinter (python3-tk on Linux)
#
# Additional files required (bundled in the same folder):
#   - archive.py  — reads/writes Wii U8 (.arc) archives
#   - common.py   — provides the Struct framework used by archive.py

import struct          # for unpacking binary data from course files
import glob
import os
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, scrolledtext

# Import the Reggie Next U8 archive parser.
# archive.py uses common.py (provides the Struct base class, WiiArchive,
# and the align helper). Both files are bundled alongside this script.
import archive
# archive.py also imports from common.py, so both must be present


def scan_folder(stage_dir, sprite_ids, progress_callback=None):
    """
    Scan every .arc file in the given folder for any of the requested sprite IDs.

    Parameters:
        stage_dir (str): Path to the Stage/ folder containing .arc files.
        sprite_ids (set): Set of sprite type IDs to search for (e.g. {259}).
        progress_callback (callable or None): Called as
            progress_callback(index, total, filename) before each file is processed.

    Returns:
        List of tuples (arc_path, area_number, sprite_id) for every match found.
    """
    results = []

    if not os.path.isdir(stage_dir):
        return results

    arc_files = glob.glob(os.path.join(stage_dir, '*.arc'))
    total = len(arc_files)

    for idx, arc_path in enumerate(sorted(arc_files)):
        if progress_callback:
            progress_callback(idx, total, os.path.basename(arc_path))

        with open(arc_path, 'rb') as f:
            data = f.read()

        # -- archive.U8 / archive.U8._load(data) --
        # Parses the U8 (.arc) archive format used by Wii games.
        # common.py provides the Struct class that defines the binary
        # layout of the U8 header and file nodes via __format__().
        # U8._load() finds the 'U\xAA8-' magic, reads the node tree and
        # string table, then populates self.files as:
        #   [(path, byte_data), ...]  with None for directories.
        try:
            arc = archive.U8()
            arc._load(data)
        except Exception:
            continue

        for name, val in arc.files:
            if not val or not name.startswith('course/course') or not name.endswith('.bin'):
                continue

            course_data = val

            if len(course_data) < 112:
                continue

            # -- Course file block table --
            # The first 112 bytes (14 × 8) are a block directory.
            # Each entry: uint32 offset + uint32 length (big-endian).
            # Block indices from Reggie Next / NSMBW documentation:
            #   0  = tileset names
            #   1  = general options
            #   7  = sprite data (index 7 in 0-based list = blocks[7])
            #   8  = loaded sprite resources
            #   9  = zone data
            #   ... etc.
            blocks = []
            getblock = struct.Struct('>II')
            for i in range(14):
                start, length = getblock.unpack_from(course_data, i * 8)
                blocks.append(course_data[start:start + length])

            # -- Sprite data format --
            # Stored in block 7. Each sprite record is 16 bytes:
            #   struct.Struct('>HHH8sxx')
            #   >   = big-endian
            #   H H = sprite type, X position
            #   H   = Y position
            #   8s  = 8 bytes of sprite-specific settings
            #   xx  = 2 unused bytes
            # The last 4 bytes of the block are always 0xFFFFFFFF (terminator).
            spritedata = blocks[7]
            sprites = set()
            sprstruct = struct.Struct('>HHH8sxx')
            for offset in range(0, len(spritedata) - 4, 16):
                try:
                    type_, = sprstruct.unpack_from(spritedata, offset)[0:1]
                    sprites.add(type_)
                except:
                    break

            for sid in sprite_ids:
                if sid in sprites:
                    area = name.replace('course/course', '').replace('.bin', '')
                    results.append((arc_path, area, sid))

    return results


class ScannerGUI:
    """
    Tkinter GUI wrapper. Lays out the controls, kicks off scan_folder() in a
    background thread, and displays results in a scrollable word-wrapped log.
    """
    def __init__(self):
        """Create the main window and build the UI."""
        self.root = tk.Tk()
        self.root.title('NSMBW Sprite Scanner')
        self.root.geometry('720x540')
        self.root.minsize(480, 360)
        self.root.option_add('*tearOff', False)

        self.scanning = False

        self._build_ui()

    def _build_ui(self):
        """Arrange all the widgets: folder entry, sprite ID entry, scan button,
        progress label, scrollable results log, and export button."""
        # --- Stage folder row ---
        folder_frame = tk.Frame(self.root)
        folder_frame.pack(fill=tk.X, padx=10, pady=(10, 0))

        tk.Label(folder_frame, text='Stage folder:').pack(side=tk.LEFT)

        self.folder_var = tk.StringVar()
        folder_entry = tk.Entry(folder_frame, textvariable=self.folder_var)
        folder_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(6, 6))

        tk.Button(folder_frame, text='Browse...', command=self._browse_folder).pack(side=tk.RIGHT)

        # --- Sprite ID row ---
        sprite_frame = tk.Frame(self.root)
        sprite_frame.pack(fill=tk.X, padx=10, pady=(6, 0))

        tk.Label(sprite_frame, text='Sprite ID(s):').pack(side=tk.LEFT)

        self.sprite_var = tk.StringVar(value='259')
        sprite_entry = tk.Entry(sprite_frame, textvariable=self.sprite_var, width=24)
        sprite_entry.pack(side=tk.LEFT, padx=(6, 6))

        tk.Label(sprite_frame, text='(comma-separated for multiple)',
                 fg='gray', font=('', 9)).pack(side=tk.LEFT)

        # --- Scan button + progress ---
        action_frame = tk.Frame(self.root)
        action_frame.pack(fill=tk.X, padx=10, pady=(6, 0))

        self.scan_btn = tk.Button(action_frame, text='Scan', command=self._start_scan)
        self.scan_btn.pack(side=tk.LEFT)

        self.progress_var = tk.StringVar()
        self.progress_lbl = tk.Label(action_frame, textvariable=self.progress_var,
                                     fg='gray')
        self.progress_lbl.pack(side=tk.LEFT, padx=(10, 0))

        # --- Results log ---
        log_frame = tk.Frame(self.root)
        log_frame.pack(fill=tk.BOTH, expand=True, padx=10, pady=(6, 10))

        top_row = tk.Frame(log_frame)
        top_row.pack(fill=tk.X)

        tk.Label(top_row, text='Results:').pack(side=tk.LEFT)

        self.export_btn = tk.Button(top_row, text='Export as .txt',
                                    command=self._export_txt, state=tk.DISABLED)
        self.export_btn.pack(side=tk.RIGHT)

        self.log = scrolledtext.ScrolledText(log_frame, wrap=tk.WORD,
                                              font=('Consolas', 10))
        self.log.pack(fill=tk.BOTH, expand=True, pady=(4, 0))

    def _browse_folder(self):
        """Open a folder picker dialog and put the chosen path into the folder Entry."""
        path = filedialog.askdirectory(title='Select Stage folder')
        if path:
            self.folder_var.set(path)

    def _start_scan(self):
        """
        Validate inputs, then start the scan in a background thread so the GUI
        stays responsive. The scan_folder() function does the heavy lifting, and
        its results are posted back to the main thread via self.root.after().
        """
        if self.scanning:
            return

        folder = self.folder_var.get().strip()
        if not folder:
            messagebox.showwarning('Missing folder', 'Please select a Stage folder.')
            return

        if not os.path.isdir(folder):
            messagebox.showerror('Invalid folder', f'Folder not found:\n{folder}')
            return

        raw = self.sprite_var.get().strip()
        if not raw:
            messagebox.showwarning('Missing sprite ID', 'Please enter at least one sprite ID.')
            return

        try:
            sprite_ids = {int(x.strip()) for x in raw.split(',') if x.strip()}
        except ValueError:
            messagebox.showerror('Invalid sprite ID', 'Sprite IDs must be integers.')
            return

        # Clear previous results and disable buttons during scan
        self.log.delete('1.0', tk.END)
        self.scanning = True
        self.scan_btn.config(state=tk.DISABLED, text='Scanning...')
        self.export_btn.config(state=tk.DISABLED)
        self.progress_var.set('Starting...')
        self._results_data = None

        # -- progress callback --
        # Called by scan_folder() before processing each .arc file.
        # Uses default-argument capture (i=idx) so the lambda holds the
        # correct values when tkinter processes it later on the main thread.
        def progress(idx, total, filename):
            self.root.after(0, lambda i=idx, t=total, f=filename: self.progress_var.set(
                f'[{i + 1}/{t}] {f}'))

        # -- done callback --
        # Scheduled via self.root.after(0, done, results) after scanning finishes.
        def done(all_results):
            items = sorted(set(all_results))
            self._results_data = items
            self.scanning = False
            self.scan_btn.config(state=tk.NORMAL, text='Scan')

            if not items:
                self.progress_var.set('Done – no levels found.')
                self.log.insert(tk.END, f'No levels contain sprite(s) {sprite_ids}.')
            else:
                self.progress_var.set(f'Done – {len(items)} level(s) found.')
                self.log.insert(tk.END, f'Found {len(items)} level(s) with sprite(s) {sprite_ids}:\n\n')
                for arc_path, area, sid in items:
                    name = os.path.basename(arc_path)
                    self.log.insert(tk.END, f'{name}  area {area}  (sprite {sid})\n')
                self.export_btn.config(state=tk.NORMAL)

        # -- worker thread target --
        def scan_thread():
            try:
                folder_results = scan_folder(folder, sprite_ids, progress_callback=progress)
            except Exception as e:
                # On error, post all UI updates back to the main thread
                self.root.after(0, lambda: self.progress_var.set(f'Error: {e}'))
                self.root.after(0, lambda: self.log.insert(tk.END, f'ERROR: {e}'))
                self.root.after(0, lambda: self.scan_btn.config(state=tk.NORMAL, text='Scan'))
                self.root.after(0, lambda: setattr(self, 'scanning', False))
                return
            self.root.after(0, done, folder_results)

        t = threading.Thread(target=scan_thread, daemon=True)
        t.start()

    def _export_txt(self):
        """Save the current results list to a user-chosen .txt file."""
        if not hasattr(self, '_results_data') or not self._results_data:
            messagebox.showwarning('Nothing to export', 'No results to export.')
            return

        path = filedialog.asksaveasfilename(
            defaultextension='.txt',
            filetypes=[('Text files', '*.txt'), ('All files', '*.*')],
            title='Save results as...')
        if not path:
            return

        sprite_ids = {x for _, _, x in self._results_data}
        with open(path, 'w', encoding='utf-8') as f:
            f.write(f'NSMBW Sprite Scanner Results\n')
            f.write(f'Sprite(s): {sprite_ids}\n')
            f.write(f'Found {len(self._results_data)} level(s)\n')
            f.write('-' * 50 + '\n')
            for arc_path, area, sid in sorted(self._results_data):
                name = os.path.basename(arc_path)
                f.write(f'{name}  area {area}  (sprite {sid})\n')

        messagebox.showinfo('Exported', f'Results saved to:\n{path}')

    def run(self):
        """Enter the tkinter event loop."""
        self.root.mainloop()


if __name__ == '__main__':
    ScannerGUI().run()