"""
Digitação por voz
Segure F9 para gravar, solte para transcrever e colar em qualquer campo.
"""
from __future__ import annotations

# ── CONFIG (edite aqui) ──────────────────────────────────────────────────────
HOTKEY   = "F9"     # tecla de ativação
LANGUAGE = "pt"     # "pt", "en", None (automático)
MODEL    = "small"  # "tiny" | "base" | "small" | "medium"
DEVICE   = "cpu"    # "cpu" ou "cuda"
# ────────────────────────────────────────────────────────────────────────────

import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.ttk as ttk
from pathlib import Path
from tkinter import messagebox

import keyboard
import numpy as np
import pyperclip
import pystray
import sounddevice as sd
from faster_whisper import WhisperModel
from PIL import Image, ImageDraw

# ── Constantes ────────────────────────────────────────────────────────────────

SAMPLE_RATE = 16_000
MODEL_REPO  = f"Systran/faster-whisper-{MODEL}"
CACHE_DIR   = Path.home() / ".cache" / "huggingface" / "hub"
MODEL_CACHE = CACHE_DIR / f"models--Systran--faster-whisper-{MODEL}"

MODEL_SIZES = {
    "tiny": "75 MB", "base": "145 MB", "small": "465 MB",
    "medium": "1.5 GB", "large-v2": "3 GB", "distil-large-v3": "1.5 GB",
}

# ── Estado global ─────────────────────────────────────────────────────────────

audio_buffer: list[np.ndarray] = []
is_recording  = False
model: WhisperModel | None = None
tray_icon: pystray.Icon | None = None
overlay: "Overlay | None" = None

# ── Ícones ────────────────────────────────────────────────────────────────────

def _make_mic(fill: str) -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)
    d.rounded_rectangle([22, 4, 42, 34], radius=10, fill=fill)   # cápsula
    d.arc([14, 18, 50, 46], start=0, end=180, fill=fill, width=3) # arco
    d.rectangle([30, 44, 34, 54], fill=fill)                      # haste
    d.rectangle([22, 54, 42, 58], fill=fill)                      # base
    return img

ICON = {
    "idle":       _make_mic("#4CAF50"),  # verde
    "recording":  _make_mic("#f44336"),  # vermelho
    "processing": _make_mic("#FF9800"),  # laranja
    "loading":    _make_mic("#9E9E9E"),  # cinza
}

# ── Overlay flutuante ─────────────────────────────────────────────────────────

class Overlay:
    """Janelinha no centro-baixo da tela, thread-safe via queue."""

    def __init__(self):
        self._q: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        self._root = tk.Tk()
        self._root.overrideredirect(True)
        self._root.attributes("-topmost", True)
        self._root.attributes("-alpha", 0.92)
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        self._root.geometry(f"+{sw // 2 - 140}+{sh - 95}")
        self._lbl = tk.Label(
            self._root, text="",
            font=("Segoe UI", 13, "bold"),
            bg="#1e1e1e", fg="white", padx=24, pady=10,
        )
        self._lbl.pack()
        self._root.withdraw()
        self._poll()
        self._root.mainloop()

    def _poll(self):
        try:
            while True:
                msg = self._q.get_nowait()
                if msg is None:
                    self._root.withdraw()
                else:
                    self._lbl.config(text=msg[0], fg=msg[1])
                    self._root.deiconify()
        except queue.Empty:
            pass
        self._root.after(40, self._poll)

    def show(self, text: str, color: str = "#ffffff"):
        self._q.put((text, color))

    def hide(self):
        self._q.put(None)

# ── Download e carregamento do modelo ─────────────────────────────────────────

def _model_cached() -> bool:
    snapshots = MODEL_CACHE / "snapshots"
    return snapshots.exists() and any(snapshots.iterdir())


def _run_with_progress(title: str, subtitle: str, fn) -> object:
    """
    Executa fn() em background e mostra janela com barra indeterminada.
    Retorna o resultado ou levanta exceção.
    """
    result: list = []
    error:  list = []

    root = tk.Tk()
    root.title("Digitação por Voz")
    root.geometry("420x110")
    root.resizable(False, False)
    root.attributes("-topmost", True)
    # Centraliza
    root.update_idletasks()
    x = (root.winfo_screenwidth()  - 420) // 2
    y = (root.winfo_screenheight() - 110) // 2
    root.geometry(f"+{x}+{y}")

    tk.Label(root, text=title,    font=("Segoe UI", 11, "bold")).pack(pady=(16, 2))
    tk.Label(root, text=subtitle, font=("Segoe UI", 9),  fg="#666").pack()
    pb = ttk.Progressbar(root, mode="indeterminate", length=380)
    pb.pack(pady=10, padx=20)
    pb.start(12)

    def worker():
        try:
            result.append(fn())
        except Exception as e:
            error.append(e)
        finally:
            root.after(0, root.destroy)

    threading.Thread(target=worker, daemon=True).start()
    root.mainloop()

    if error:
        raise error[0]
    return result[0] if result else None


def _download_model() -> None:
    from huggingface_hub import snapshot_download
    size = MODEL_SIZES.get(MODEL, "?")
    _run_with_progress(
        f"Baixando modelo Whisper '{MODEL}' ({size})...",
        "Isso acontece apenas uma vez. Mantenha a conexão ativa.",
        lambda: snapshot_download(repo_id=MODEL_REPO),
    )


def _load_model() -> WhisperModel:
    return _run_with_progress(
        f"Carregando modelo '{MODEL}'...",
        "Aguarde alguns segundos.",
        lambda: WhisperModel(MODEL, device=DEVICE, compute_type="int8"),
    )


def _fatal(msg: str) -> None:
    root = tk.Tk()
    root.withdraw()
    messagebox.showerror("Digitação por Voz — Erro", msg)
    root.destroy()
    sys.exit(1)

# ── Áudio e transcrição ───────────────────────────────────────────────────────

def _audio_callback(indata, frames, time_info, status):
    if is_recording:
        audio_buffer.append(indata.copy())


def _set_idle():
    if tray_icon:
        tray_icon.icon  = ICON["idle"]
        tray_icon.title = f"Digitação por Voz — Segure {HOTKEY} para gravar"


def _transcribe(audio_data: np.ndarray) -> None:
    if tray_icon:
        tray_icon.icon  = ICON["processing"]
        tray_icon.title = "Digitação por Voz — Transcrevendo..."
    if overlay:
        overlay.show("⟳  Transcrevendo...", "#aaaaff")

    try:
        segs, _ = model.transcribe(
            audio_data, language=LANGUAGE, beam_size=5, vad_filter=True,
        )
        text = "".join(s.text for s in segs).strip()
    except Exception as e:
        if overlay:
            overlay.show(f"Erro na transcrição", "#ff6666")
        time.sleep(2)
        if overlay: overlay.hide()
        _set_idle()
        return

    if text:
        pyperclip.copy(text)
        time.sleep(0.05)
        keyboard.send("ctrl+v")
        preview = text[:55] + ("…" if len(text) > 55 else "")
        if overlay:
            overlay.show(f"✓  {preview}", "#66ff99")
    else:
        if overlay:
            overlay.show("— Nenhuma fala detectada", "#ffaa44")

    time.sleep(2)
    if overlay: overlay.hide()
    _set_idle()

# ── Hotkeys ───────────────────────────────────────────────────────────────────

def on_press(event):
    global is_recording
    if not is_recording:
        audio_buffer.clear()
        is_recording = True
        if tray_icon:
            tray_icon.icon  = ICON["recording"]
            tray_icon.title = "Digitação por Voz — Gravando..."
        if overlay:
            overlay.show("●  Gravando...", "#ff5555")


def on_release(event):
    global is_recording
    is_recording = False

    if not audio_buffer:
        if overlay: overlay.hide()
        _set_idle()
        return

    audio = np.concatenate(audio_buffer, axis=0).flatten()

    if len(audio) < SAMPLE_RATE * 0.3:
        if overlay: overlay.show("— Muito curto", "#ffaa44")
        time.sleep(1)
        if overlay: overlay.hide()
        _set_idle()
        return

    threading.Thread(target=_transcribe, args=(audio,), daemon=True).start()

# ── Setup pystray ─────────────────────────────────────────────────────────────

def _setup(icon: pystray.Icon) -> None:
    global overlay

    icon.visible = True
    overlay = Overlay()

    # Microfone
    try:
        stream = sd.InputStream(
            samplerate=SAMPLE_RATE, channels=1,
            dtype="float32", callback=_audio_callback,
        )
        stream.start()
    except Exception as e:
        _fatal(
            f"Não foi possível acessar o microfone:\n{e}\n\n"
            "Verifique se há um microfone conectado e com permissão."
        )

    # Hotkey
    try:
        keyboard.on_press_key(HOTKEY, on_press)
        keyboard.on_release_key(HOTKEY, on_release)
    except Exception as e:
        _fatal(f"Não foi possível registrar o atalho {HOTKEY}:\n{e}")

    _set_idle()

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    global model, tray_icon

    # 1. Baixar modelo se necessário
    if not _model_cached():
        try:
            _download_model()
        except Exception as e:
            _fatal(
                f"Falha ao baixar o modelo:\n{e}\n\n"
                "Verifique sua conexão com a internet e tente novamente."
            )

    # 2. Carregar modelo
    try:
        model = _load_model()
    except Exception as e:
        _fatal(f"Falha ao carregar o modelo:\n{e}")

    # 3. Bandeja do sistema
    menu = pystray.Menu(
        pystray.MenuItem(f"Segure {HOTKEY} para gravar", None, enabled=False),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Sair", lambda icon, _: icon.stop()),
    )
    tray_icon = pystray.Icon(
        name="digitacao-voz",
        icon=ICON["loading"],
        title="Digitação por Voz — Iniciando...",
        menu=menu,
    )
    tray_icon.run(setup=_setup)  # bloqueia a thread principal


if __name__ == "__main__":
    main()
