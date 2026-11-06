#!/usr/bin/env python3

import logging

class _AspectWarningFilter(logging.Filter):
    def filter(self, record):
        return "fixed data aspect with adjustable data limits" not in record.getMessage()

_aspect_filter = _AspectWarningFilter()
logging.getLogger('matplotlib.axes._base').addFilter(_aspect_filter)
logging.getLogger('matplotlib').addFilter(_aspect_filter)

import sys
import os

def main():
    # CLIフラグの確認
    if "--batch-tk" in sys.argv:
        _run_tkinter_batch()
        return

    if "--batch" in sys.argv:
        # PySide6 が利用可能で、かつ --tkinter が指定されていない場合は PySide6 Batch Mode を起動
        if "--tkinter" not in sys.argv:
            try:
                from ui.pyside_batch_mode import main as run_pyside_batch
                run_pyside_batch()
                return
            except ImportError:
                pass
        # フォールバック: Tkinter版 Batch Wing Mode
        _run_tkinter_batch()
        return

    # PySide6 が利用可能で、かつ --tkinter が指定されていない場合はモダンランチャーを起動
    if "--tkinter" not in sys.argv:
        try:
            from ui.pyside_launcher import main as run_pyside_launcher
            run_pyside_launcher()
            return
        except ImportError:
            pass

    # フォールバック: Tkinter版 ランチャー
    _run_tkinter_launcher()


def _run_tkinter_batch():
    import tkinter as tk
    from ui.batch_mode import RibGeneratorGUI_Batch
    root = tk.Tk()
    root.title("WingGenerator - Ver.1.0.0 (Batch Wing Mode - Tkinter)")
    root.geometry("1450x920")
    root.minsize(1200, 750)
    root.eval('tk::PlaceWindow . center')
    app = RibGeneratorGUI_Batch(root)
    root.mainloop()


def _run_tkinter_launcher():
    import tkinter as tk
    from ui.batch_mode import RibGeneratorGUI_Batch
    from ui.foam_mode import FoamCutterGUI
    from ui.fin_mode import WingtipFinGUI

    root = tk.Tk()
    root.title("WingGenerator - Ver.1.0.0 (Mode Select - Tkinter)")
    root.geometry("1020x280")
    root.eval('tk::PlaceWindow . center')
    
    def start_batch():
        for w in root.winfo_children(): w.destroy()
        root.geometry("1450x920")
        root.minsize(1200, 750)
        root.eval('tk::PlaceWindow . center')
        app = RibGeneratorGUI_Batch(root)
        
    def start_foam_cam():
        for w in root.winfo_children(): w.destroy()
        root.geometry("1200x880")
        root.minsize(1050, 750)
        root.eval('tk::PlaceWindow . center')
        app = FoamCutterGUI(root)

    def start_fin_gen():
        for w in root.winfo_children(): w.destroy()
        root.geometry("1280x880")
        root.minsize(1100, 750)
        root.eval('tk::PlaceWindow . center')
        app = WingtipFinGUI(root)
        
    def start_foam_cam_pyside():
        import subprocess
        subprocess.Popen([sys.executable, "run_foam_pyside.py"])

    tk.Label(root, text="Select Generation Mode", font=("Arial", 16, "bold")).pack(pady=(25, 15))
    btn_frame = tk.Frame(root); btn_frame.pack()
    tk.Button(btn_frame, text="Batch Wing Mode\n(翼全体のリブ設計)", font=("Arial", 11), width=18, height=3, bg="lightblue", command=start_batch).pack(side=tk.LEFT, padx=6)
    tk.Button(btn_frame, text="4-Axis Foam CAM\n(Tkinter版)", font=("Arial", 11), width=18, height=3, bg="lightyellow", command=start_foam_cam).pack(side=tk.LEFT, padx=6)
    tk.Button(btn_frame, text="4-Axis Foam CAM\n(PySide6 実験版)", font=("Arial", 11), width=18, height=3, bg="#d4edda", command=start_foam_cam_pyside).pack(side=tk.LEFT, padx=6)
    tk.Button(btn_frame, text="Wingtip Fin Gen\n(翼端フィン設計)", font=("Arial", 11), width=18, height=3, bg="#e8d8f8", command=start_fin_gen).pack(side=tk.LEFT, padx=6)
    root.mainloop()


if __name__ == "__main__":
    main()