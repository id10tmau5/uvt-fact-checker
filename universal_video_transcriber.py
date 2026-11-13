#!/usr/bin/env python3
# ==============================================================================================
# Script      : universal_video_transcriber.py
#
# Purpose     : A cross-platform CLI utility to extract audio from video URLs or local files, 
#               transcribe it using Whisper AI, and optionally fact-check/summarize the output 
#               via Google Fact Check and LLM APIs. Includes OS-aware bootstrapping, encryption, 
#               and GUI wrapper generation.
#
# Author      : Rocky Cooper
# Created     : 2026-04-09
# Edited      : 2026-08-25
# Version     : 1.15.7
#
# Dependencies:
#   [Android / Termux]
#     - F-Droid (Apps & Add-ons): Termux, Termux:API, Termux:Widget
#     - System Packages (pkg)   : tur-repo, python-numpy, python-torch, python-cryptography, rust, binutils, cmake, ninja, ffmpeg
#     - Python Packages (pip)   : yt-dlp, openai-whisper (no-deps) + its pure python deps
#
#   [Linux Distributions]
#     - System Packages (apt)   : ffmpeg, python3-cryptography, libnotify-bin
#     - Python Packages (pip)   : yt-dlp, openai-whisper
#
# Usage       : python universal_video_transcriber.py -h  (Displays the Help Menu)
#               uvt  (Starts the interactive selection menu)
#               uvt https://youtu.be/example  (Runs with default options)
#               uvt /sdcard/Movies/video.mp4 -l  (Uses smaller AI model)
#               uvt https://facebook.com/video -o  (Automatically opens Markdown report)
#               uvt --reset   (Safely wipes all config and keys)
#               uvt --purge   (Deletes all saved transcripts)
#               uvt --clear-cache (Wipes Whisper AI models to force re-download)
#               uvt --repair  (Purges cache and forces clean reinstallation of dependencies)
# ==============================================================================================

import os
import sys
import subprocess
import shutil
import platform

VERSION = "1.15.7"

# --- OS ENVIRONMENT DETECTION ---
IS_TERMUX = os.name == "posix" and "com.termux" in os.environ.get("PREFIX", "")
IS_LINUX = os.name == "posix" and not IS_TERMUX

# --- TERMUX MULTIPROCESSING PATCH ---
if IS_TERMUX:
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
    os.environ["NUMEXPR_NUM_THREADS"] = "1"
    os.environ["JOBLIB_MULTIPROCESSING"] = "0"
    os.environ["LOKY_MAX_CPU_COUNT"] = "1"
    
    import multiprocessing.spawn
    multiprocessing.spawn.get_command_line = lambda **kwds: ["true"]
    
    import types
    try:
        import _multiprocessing
        mock_mp = _multiprocessing
    except ImportError:
        mock_mp = types.ModuleType('_multiprocessing')
        sys.modules['_multiprocessing'] = mock_mp

    class MockSemLock:
        SEM_VALUE_MAX = 2147483647
        def __init__(self, *args, **kwargs):
            self.handle = 1
            self.name = "mock_semlock"
        def acquire(self, *args, **kwargs): return True
        def release(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args, **kwargs): pass
        def _get_value(self): return 1
        def _is_mine(self): return True
        
    mock_mp.SemLock = MockSemLock
    mock_mp.sem_unlink = lambda *args: None
    mock_mp.flags = {}
    mock_mp.dict = {}
    
    try:
        import multiprocessing
        import multiprocessing.resource_tracker
        def dummy_tracker(*args, **kwargs): pass
        multiprocessing.resource_tracker.register = dummy_tracker
        multiprocessing.resource_tracker.unregister = dummy_tracker
        multiprocessing.resource_tracker.getfd = dummy_tracker
        multiprocessing.resource_tracker.ensure_running = dummy_tracker
    except ImportError:
        pass


# --- TERMUX NUMBA PATCH ---
if IS_TERMUX:
    try:
        import numba
    except ImportError:
        import types
        mock_numba = types.ModuleType('numba')
        
        def dummy_jit(*args, **kwargs):
            def decorator(func):
                return func
            if len(args) == 1 and callable(args[0]):
                return args[0]
            return decorator
            
        mock_numba.jit = dummy_jit
        mock_numba.njit = dummy_jit
        mock_numba.cfunc = dummy_jit
        mock_numba.prange = range
        
        sys.modules['numba'] = mock_numba


# --- RAW INTERCEPTION (REPAIR/CACHE CLEAR) ---
if "--clear-cache" in sys.argv or "-c" in sys.argv:
    print("\n[INFO] --- UVT Cache Clear Initiated ---")
    print("[INFO] Purging Python pip cache...")
    subprocess.run([sys.executable, "-m", "pip", "cache", "purge"])
    
    whisper_cache = os.path.join(os.path.expanduser("~"), ".cache", "whisper")
    if os.path.exists(whisper_cache):
        print(f"[INFO] Wiping corrupted Whisper model cache at: {whisper_cache}")
        shutil.rmtree(whisper_cache)
        
    print("\n[SUCCESS] Cache clear complete.\n")
    sys.exit(0)

if "--repair" in sys.argv:
    print("\n[INFO] --- UVT Repair Mode Initiated ---")
    print("[INFO] 1/3: Purging Python pip cache...")
    subprocess.run([sys.executable, "-m", "pip", "cache", "purge"])
    
    print("\n[INFO] 2/3: Forcing clean reinstallation of Python dependencies...")
    if IS_TERMUX:
        subprocess.run([sys.executable, "-m", "pip", "uninstall", "cffi", "cryptography", "-y"])
        subprocess.run("pkg reinstall python-cryptography -y", shell=True)
        subprocess.run([sys.executable, "-m", "pip", "install", "setuptools-rust"])
        subprocess.run([sys.executable, "-m", "pip", "install", "yt-dlp", "more-itertools", "tiktoken", "tqdm", "regex"])
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--force-reinstall", "openai-whisper"])
    else:
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-cache-dir", "--force-reinstall", "yt-dlp", "openai-whisper"])
    
    print("\n[INFO] 3/3: Wiping local configuration...")
    repair_conf = os.path.join(os.path.expanduser("~"), ".config", "uvt")
    if os.path.exists(repair_conf):
        shutil.rmtree(repair_conf)
        
    print("\n[SUCCESS] Repair complete. Transitioning to normal startup...\n")
    sys.argv.remove("--repair")

# Set an environment variable so the restarted script knows it already ran bootstrap
if os.environ.get("UVT_BOOTSTRAPPED") == "1":
    pass
else:
    def bootstrap_dependencies():
        # Do a real import test instead of only checking whether package metadata exists.
        # After a Termux/Python upgrade, a package can still be present on disk while one
        # of its transitive dependencies is missing, which makes find_spec() a false pass.
        missing = False
        import importlib
        for req in ['yt_dlp', 'whisper', 'cryptography']:
            try:
                importlib.import_module(req)
            except Exception as e:
                print(f"[INIT] Dependency check failed for {req}: {e}")
                missing = True
                break

        if missing:
            print("[INIT] Missing dependencies detected. Bootstrapping environment...")
            try:
                if IS_TERMUX:
                    subprocess.run("pkg update -y", shell=True)
                    subprocess.run("pkg install python-cryptography ffmpeg termux-api which -y", shell=True)
                    
                    print("[INIT] Adding Termux Science Repository for pre-compiled ML libraries...")
                    subprocess.run("pkg install tur-repo -y", shell=True)
                    subprocess.run("pkg install python-numpy python-torch rust binutils cmake ninja -y", shell=True)
                    
                    subprocess.run([sys.executable, "-m", "pip", "install", "setuptools-rust"])
                    subprocess.run([sys.executable, "-m", "pip", "install", "yt-dlp", "more-itertools", "tiktoken", "tqdm", "regex"])
                    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "openai-whisper"])
                    
                elif IS_LINUX:
                    print("[INIT] Linux detected. Attempting to install via apt (may require sudo)...")
                    subprocess.run("sudo apt-get update -y", shell=True)
                    subprocess.run("sudo apt-get install python3-cryptography ffmpeg libnotify-bin -y", shell=True)
                    subprocess.run([sys.executable, "-m", "pip", "install", "yt-dlp", "openai-whisper"])
                
                print("[INIT] Dependencies installed. Restarting script...")
                os.environ["UVT_BOOTSTRAPPED"] = "1"
                os.execv(sys.executable, [sys.executable] + sys.argv)
            except Exception as e:
                print(f"[FATAL] Bootstrapping failed: {e}")
                print("Please manually install: yt-dlp, openai-whisper, cryptography, and ffmpeg.")
                sys.exit(1)

    bootstrap_dependencies()

# --- STANDARD IMPORTS ---
import json
import argparse
import threading
import time
import getpass
import urllib.request
import urllib.parse
from datetime import datetime
from cryptography.fernet import Fernet

WIDGET_INSTRUCTIONS = """
==================================================
 💡 NEXT STEPS (OPTIONAL): Add Android Home Shortcut
==================================================
 To make running UVT faster, you can add a 1-tap widget
 to your Android home screen.

 1. Ensure you have installed 'Termux:Widget' from F-Droid.
 2. Go to your Android Home Screen and long-press an empty space.
 3. Select 'Widgets'.
 4. Scroll to 'Termux:Widget' and drag the 1x1 icon to your screen.
 5. Select 'UVT_Quick_Check.sh' from the pop-up list.

 Now you can tap that icon anytime to paste a video URL!
==================================================
"""

# --- CONFIGURATION & PATHS ---
HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(HOME, ".config", "uvt")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
KEY_FILE = os.path.join(CONFIG_DIR, ".uvt_key")
BASE_OUT_DIR = os.path.join(HOME, "UVT_transcripts")
TEMP_DIR = os.path.join(BASE_OUT_DIR, "Processing")
SHORTCUTS_DIR = os.path.join(HOME, ".shortcuts")

# --- PROVIDER REGISTRY ---
PROVIDERS = {
    "1": "OpenAI / ChatGPT",
    "2": "Anthropic / Claude",
    "3": "Google / Gemini",
    "4": "Perplexity AI / Perplexity",
    "5": "xAI / Grok",
    "6": "DeepSeek / DeepSeek",
    "7": "Custom / Local",
    "0": "Skip Fact-Check (no AI analysis)"
}

# --- SYSTEM SETUP & ENCRYPTION ---
def setup_environment():
    try:
        current_script_path = os.path.abspath(__file__)
        target_script_path = os.path.join(HOME, "universal_video_transcriber.py")
        
        if current_script_path != target_script_path:
            print(f"[INIT] Moving script from {current_script_path} to permanent home...")
            shutil.copy2(current_script_path, target_script_path)
            os.chmod(target_script_path, 0o755)
            active_script_path = target_script_path
        else:
            active_script_path = current_script_path

        os.makedirs(BASE_OUT_DIR, exist_ok=True)
        os.makedirs(CONFIG_DIR, exist_ok=True)
        os.makedirs(TEMP_DIR, exist_ok=True)
        
        if IS_TERMUX:
            os.makedirs(SHORTCUTS_DIR, exist_ok=True)
        
        for f in os.listdir(TEMP_DIR):
            file_path = os.path.join(TEMP_DIR, f)
            if os.path.isfile(file_path):
                os.remove(file_path)

        if IS_TERMUX:
            if shutil.which("termux-wake-lock") is None:
                subprocess.run("pkg install termux-api -y", shell=True, stdout=subprocess.DEVNULL)

        bashrc_path = os.path.join(HOME, ".bashrc")
        alias_cmd = f"alias uvt='python {active_script_path}'\n"
        
        alias_exists = False
        if os.path.exists(bashrc_path):
            with open(bashrc_path, "r") as f:
                if "alias uvt=" in f.read():
                    alias_exists = True
                    
        if not alias_exists:
            with open(bashrc_path, "a") as f:
                f.write(f"\n# Universal Video Transcriber Alias\n{alias_cmd}")
            print(f"\n[NOTICE] Created 'uvt' command alias in ~/.bashrc pointing to {active_script_path}")
            print(f"[NOTICE] Restart your terminal or type 'source ~/.bashrc' if the 'uvt' command is not immediately available.")

        if IS_TERMUX:
            shortcut_file = os.path.join(SHORTCUTS_DIR, "UVT_Quick_Check.sh")
            if not os.path.exists(shortcut_file):
                shortcut_code = f"""#!/bin/bash
INPUT_JSON=$(termux-dialog text -i "Paste Video URL here..." -t "UVT Quick Check")
if [ -z "$INPUT_JSON" ]; then
    termux-toast "UVT Canceled: No input provided."
    exit 0
fi
URL=$(python -c "import sys, json; print(json.loads(sys.argv[1]).get('text', ''))" "$INPUT_JSON")
if [ -n "$URL" ]; then
    termux-toast "Starting UVT Processing..."
    python {active_script_path} "$URL"
else
    termux-toast "UVT Canceled: No URL provided."
fi
"""
                with open(shortcut_file, "w") as f:
                    f.write(shortcut_code)
                os.chmod(shortcut_file, 0o700)
                print("[NOTICE] Created GUI Shortcut in ~/.shortcuts/UVT_Quick_Check.sh")

    except Exception as e:
        print(f"[FATAL] Setup failed: {e}")
        sys.exit(1)

setup_environment()

# --- SYSTEM MANAGEMENT FUNCTIONS ---

def clear_whisper_cache():
    """Wipes the Whisper model cache to force a fresh download."""
    print("\n[INFO] Checking Whisper cache...")
    whisper_cache = os.path.join(HOME, ".cache", "whisper")
    if not os.path.exists(whisper_cache):
        print("[INFO] No Whisper cache found.")
        return

    print(f"[WARNING] Found Whisper cache at {whisper_cache}")
    confirm = input("Are you sure you want to PERMANENTLY delete it? [y/N]: ").strip().lower()
    
    if confirm == 'y':
        shutil.rmtree(whisper_cache)
        print("[SUCCESS] Whisper cache has been cleared.\n")
    else:
        print("[ABORT] Cache clear canceled.\n")

def purge_transcripts():
    """Safely deletes all saved .md reports from the output directory."""
    print("\n[INFO] Checking saved transcripts...")
    if not os.path.exists(BASE_OUT_DIR):
        print("[INFO] No transcripts folder found.")
        return

    files_to_delete = [f for f in os.listdir(BASE_OUT_DIR) if os.path.isfile(os.path.join(BASE_OUT_DIR, f))]
    if not files_to_delete:
        print("[INFO] No saved transcripts to delete.")
        return

    print(f"[WARNING] Found {len(files_to_delete)} saved transcripts.")
    confirm = input("Are you sure you want to PERMANENTLY delete them? [y/N]: ").strip().lower()
    
    if confirm == 'y':
        for f in files_to_delete:
            os.remove(os.path.join(BASE_OUT_DIR, f))
        print("[SUCCESS] All saved transcripts have been purged.\n")
    else:
        print("[ABORT] Purge canceled.\n")

def reset_environment():
    """Wipes configuration and optionally purges transcripts."""
    try:
        print("\n" + "="*50)
        print(" ⚠️  FACTORY RESET INITIATED ⚠️")
        print("="*50)
        print(" This will completely erase:")
        print("  - Your encrypted API keys")
        print("  - The master decryption key")
        print("  - The GUI widget shortcut")
        print("  - Temporary processing files")

        confirm1 = input("\n Are you absolutely sure you want to reset? [y/N]: ").strip().lower()
        if confirm1 == 'y':
            confirm2 = input(" Do you ALSO want to delete all saved transcripts? [y/N]: ").strip().lower()

            print("\n[INFO] Wiping configuration...")
            if os.path.exists(CONFIG_DIR):
                shutil.rmtree(CONFIG_DIR)
            
            shortcut = os.path.join(SHORTCUTS_DIR, "UVT_Quick_Check.sh")
            if os.path.exists(shortcut):
                os.remove(shortcut)
                
            if os.path.exists(TEMP_DIR):
                shutil.rmtree(TEMP_DIR)

            if confirm2 == 'y':
                print("[INFO] Purging saved transcripts...")
                if os.path.exists(BASE_OUT_DIR):
                    for f in os.listdir(BASE_OUT_DIR):
                        file_path = os.path.join(BASE_OUT_DIR, f)
                        if os.path.isfile(file_path):
                            os.remove(file_path)

            print("[SUCCESS] Environment reset. Run the script again to set up from scratch.")
        else:
            print("\n[ABORT] Reset canceled.")
    except Exception as e:
        print(f"[ERROR] Reset failed: {e}")
    sys.exit(0)


def get_encryption_key():
    key = None
    try:
        if os.path.exists(KEY_FILE):
            with open(KEY_FILE, "rb") as f:
                key = f.read()
        else:
            key = Fernet.generate_key()
            with open(KEY_FILE, "wb") as f:
                f.write(key)
            os.chmod(KEY_FILE, 0o600)
    except Exception as e:
        print(f"[ERROR] Encryption key management failed: {e}")
    
    return key


# --- KEY MANAGEMENT ---

def manage_keys():
    provider_name = None
    decrypted_config = {}
    try:
        cipher_suite = Fernet(get_encryption_key())
        config = {}
        
        if os.path.exists(CONFIG_FILE):
            with open(CONFIG_FILE, "r") as f:
                config = json.load(f)
            for k, v in config.items():
                decrypted_config[k] = cipher_suite.decrypt(v.encode()).decode()

        print("\n--- AI Provider Selection ---")
        # Ensure correct numeric ordering
        keys = sorted([k for k in PROVIDERS.keys() if k != "0"], key=int)
        keys.append("0")
        
        for k in keys:
            v = PROVIDERS[k]
            status = "[KEY SAVED]" if v in decrypted_config and v != "Skip Fact-Check (no AI analysis)" else ""
            print(f"{k}. {v:<35} {status}")

        choice = input("\nSelect a provider (number): ").strip()
        provider_name = PROVIDERS.get(choice)

        if not provider_name or provider_name == "Skip Fact-Check (no AI analysis)":
            return None, None

        keys_updated = False
        if provider_name not in decrypted_config:
            new_key = getpass.getpass(f"Enter API Key for {provider_name} (Enter 'none' for local): ")
            decrypted_config[provider_name] = new_key
            keys_updated = True
        
        if "Google_FactCheck_Key" not in decrypted_config:
            gf_key = getpass.getpass("Enter Google Fact Check Tool API Key: ")
            decrypted_config["Google_FactCheck_Key"] = gf_key
            keys_updated = True

        if keys_updated:
            encrypted_config = {}
            for k, v in decrypted_config.items():
                encrypted_config[k] = cipher_suite.encrypt(v.encode()).decode()
            with open(CONFIG_FILE, "w") as f:
                json.dump(encrypted_config, f)
            os.chmod(CONFIG_FILE, 0o600)

    except Exception as e:
        print(f"[ERROR] Key management failed: {e}")
    
    return provider_name, decrypted_config

# --- RESOURCE MONITORING ---

def monitor_system(stop_event):
    try:
        while not stop_event.is_set():
            with open("/proc/stat", "r") as f:
                cpu_line = f.readline().split()[1:]
            cpu_times = [float(x) for x in cpu_line]
            idle_time = cpu_times[3] + cpu_times[4]
            total_time = sum(cpu_times)
            
            time.sleep(0.5)
            
            with open("/proc/stat", "r") as f:
                cpu_line_end = f.readline().split()[1:]
            cpu_times_end = [float(x) for x in cpu_line_end]
            idle_time_end = cpu_times_end[3] + cpu_times_end[4]
            total_time_end = sum(cpu_times_end)
            
            total_delta = total_time_end - total_time
            idle_delta = idle_time_end - idle_time
            cpu_pct = 100.0 * (1.0 - idle_delta / total_delta) if total_delta > 0 else 0.0

            meminfo = {}
            with open("/proc/meminfo", "r") as f:
                for line in f:
                    parts = line.split()
                    meminfo[parts[0].strip(":")] = int(parts[1])
            total_mem = meminfo.get("MemTotal", 1)
            avail_mem = meminfo.get("MemAvailable", meminfo.get("MemFree", 0))
            ram_pct = 100.0 * (1.0 - (avail_mem / total_mem))

            sys.stdout.write(f"\r[UTIL] CPU: {cpu_pct:.1f}% | RAM: {ram_pct:.1f}% | Processing... ")
            sys.stdout.flush()
    except Exception:
        spinner = ['|', '/', '-', '\\']
        idx = 0
        while not stop_event.is_set():
            sys.stdout.write(f"\r[UTIL] AI Engine Processing... {spinner[idx % len(spinner)]}   ")
            sys.stdout.flush()
            idx += 1
            time.sleep(0.2)

# --- PROCESSING FUNCTIONS ---

def get_audio(source):
    import yt_dlp
    audio_path = None
    
    # Supress yt_dlp logging so it doesn't break the spinning animation
    class MyLogger:
        def debug(self, msg): pass
        def warning(self, msg): pass
        def error(self, msg): print(msg)
        
    try:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = os.path.join(TEMP_DIR, f"audio_{timestamp}")
        
        ydl_opts = {
            "format": "bestaudio/best",
            "outtmpl": target_path,
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}],
            "quiet": True,
            "logger": MyLogger()
        }

        if source.startswith("http://") or source.startswith("https://"):
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                ydl.download([source])
        elif os.path.isfile(source):
            cmd = ["ffmpeg", "-i", source, "-q:a", "0", "-map", "a", f"{target_path}.mp3", "-y", "-loglevel", "quiet"]
            subprocess.run(cmd, check=True)
        else:
            raise ValueError("Input is not a valid URL or existing file path.")
            
        audio_path = f"{target_path}.mp3"
    except Exception as e:
        print(f"\n[ERROR] Source processing failed: {e}")
    
    return audio_path

def transcribe(audio_path, low_power):
    transcript_text = None
    try:
        import whisper
        import torch
        
        # FINAL SAFEGUARD: Force PyTorch onto CPU with 1 thread to avoid C++ memory locks
        torch.set_num_threads(1)
        model_size = "tiny" if low_power else "base"
        model = whisper.load_model(model_size)
        
        is_arm = any(arch in platform.machine().lower() for arch in ['arm', 'aarch64'])
        
        result = model.transcribe(audio_path, fp16=not is_arm)
        transcript_text = result["text"]
    except Exception as e:
        print(f"\n[ERROR] Transcription failed: {e}")
        raise e
    
    return transcript_text

# --- API DYNAMIC MODEL FETCHERS ---

def get_gemini_model_candidates(api_key):
    """Return stable text-capable Gemini Flash models in preferred failover order.

    Full Flash models are preferred for analysis quality. Stable Flash-Lite models are
    retained as last-resort fallbacks because they can remain available when the larger
    Flash pool is under capacity pressure.
    """
    import re

    fallback_full = [
        "models/gemini-3.7-flash",
        "models/gemini-3.6-flash",
        "models/gemini-3.5-flash",
        "models/gemini-2.5-flash",
    ]
    fallback_lite = [
        "models/gemini-3.5-flash-lite",
        "models/gemini-3.1-flash-lite",
        "models/gemini-2.5-flash-lite",
    ]

    discovered_full = []
    discovered_lite = []

    try:
        url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=30) as response:
            models_data = json.loads(response.read().decode())

        stable_flash_re = re.compile(
            r"^models/gemini-(\d+(?:\.\d+)*)-flash(?P<lite>-lite)?$"
        )

        for model in models_data.get("models", []):
            name = model.get("name", "")
            match = stable_flash_re.match(name)
            if not match:
                continue

            methods = model.get("supportedGenerationMethods", [])
            if methods and "generateContent" not in methods:
                continue

            version_tuple = tuple(int(part) for part in match.group(1).split("."))
            item = (version_tuple, name)

            if match.group("lite"):
                discovered_lite.append(item)
            else:
                discovered_full.append(item)

        discovered_full.sort(key=lambda item: item[0], reverse=True)
        discovered_lite.sort(key=lambda item: item[0], reverse=True)

    except Exception as e:
        print(f"\n[WARNING] Dynamic Gemini model fetch failed: {e}")

    ordered = [name for _, name in discovered_full]
    ordered.extend(name for _, name in discovered_lite)

    # Preserve known stable fallbacks even if Google's model-list response is incomplete.
    # Full Flash remains ahead of Flash-Lite for the fact-checking workload.
    for model in fallback_full + fallback_lite:
        if model not in ordered:
            ordered.append(model)

    return ordered


def get_latest_gemini_model(api_key):
    """Compatibility wrapper returning the first stable Gemini Flash candidate."""
    return get_gemini_model_candidates(api_key)[0]

def get_latest_openai_model(api_key):
    """Dynamically queries OpenAI's API to find the latest available standard text model."""
    try:
        url = "https://api.openai.com/v1/models"
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {api_key}"})
        with urllib.request.urlopen(req) as response:
            models_data = json.loads(response.read().decode())
        
        # Look for standard gpt text models, avoiding audio, realtime, or specialized variants
        gpt_models = [m['id'] for m in models_data.get('data', []) 
                      if m['id'].startswith('gpt-') 
                      and 'realtime' not in m['id'] 
                      and 'audio' not in m['id']
                      and 'vision' not in m['id']
                      and 'instruct' not in m['id']]
        if gpt_models:
            gpt_models.sort(reverse=True) # e.g. gpt-5, gpt-4o...
            return gpt_models[0]
    except Exception as e:
        print(f"\n[WARNING] Dynamic OpenAI model fetch failed: {e}")
    return "gpt-4o"

def get_latest_anthropic_model(api_key):
    """Dynamically queries Anthropic's API to find the latest available 'fast' (haiku) model."""
    try:
        url = "https://api.anthropic.com/v1/models"
        req = urllib.request.Request(url, headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        with urllib.request.urlopen(req) as response:
            models_data = json.loads(response.read().decode())
        
        # Filter specifically for 'haiku' (Anthropic's designated fast/cheap tier)
        haiku_models = [m['id'] for m in models_data.get('data', []) if 'haiku' in m['id']]
        if haiku_models:
            haiku_models.sort(reverse=True)
            return haiku_models[0]
    except Exception as e:
        print(f"\n[WARNING] Dynamic Anthropic model fetch failed: {e}")
    return "claude-3-5-haiku-latest"

def get_latest_perplexity_model():
    # Perplexity API endpoint uses a fixed model name for its standard fast chat.
    return "sonar"

def get_latest_grok_model():
    # xAI API endpoint
    return "grok-beta"

def get_latest_deepseek_model():
    # Deepseek API endpoint
    return "deepseek-chat"

# --- HTTP / API HELPERS ---

def _read_http_error(e):
    """Return a useful diagnostic string from an urllib HTTPError."""
    body = ""
    try:
        body = e.read().decode("utf-8", errors="replace")
    except Exception:
        pass

    retry_after = None
    try:
        retry_after = e.headers.get("Retry-After")
    except Exception:
        pass

    api_status = None
    api_message = None
    if body:
        try:
            payload = json.loads(body)
            err = payload.get("error", {}) if isinstance(payload, dict) else {}
            api_status = err.get("status")
            api_message = err.get("message")
        except Exception:
            api_message = body[:800]

    pieces = [f"HTTP {getattr(e, 'code', '?')} {getattr(e, 'reason', '')}".strip()]
    if api_status:
        pieces.append(str(api_status))
    if api_message:
        pieces.append(str(api_message))
    if retry_after:
        pieces.append(f"Retry-After={retry_after}s")
    return " | ".join(pieces), retry_after, api_message or body


class GeminiResponseError(RuntimeError):
    """Raised when Gemini returned HTTP 200 but no usable final text."""

    def __init__(self, message, retryable=True):
        super().__init__(message)
        self.retryable = retryable


def _extract_gemini_text(payload, model_name):
    """Safely extract all non-thought text parts from a Gemini response.

    Gemini can legitimately return HTTP 200 with no content.parts. Instead of crashing
    with KeyError('parts'), surface the finish reason / prompt feedback so UVT can retry
    or fail over intelligently.
    """
    prompt_feedback = payload.get("promptFeedback") or {}
    block_reason = prompt_feedback.get("blockReason")
    if block_reason:
        raise GeminiResponseError(
            f"{model_name} blocked the prompt: {block_reason}",
            retryable=False,
        )

    candidates = payload.get("candidates") or []
    if not candidates:
        model_status = payload.get("modelStatus") or {}
        status_text = model_status.get("message") or model_status.get("status") or "unknown"
        raise GeminiResponseError(
            f"{model_name} returned HTTP 200 but no candidates "
            f"(model status: {status_text}).",
            retryable=True,
        )

    candidate = candidates[0] or {}
    finish_reason = candidate.get("finishReason") or "UNSPECIFIED"
    finish_message = candidate.get("finishMessage") or ""
    content = candidate.get("content") or {}
    parts = content.get("parts") or []

    text_parts = []
    for part in parts:
        if not isinstance(part, dict):
            continue
        # Do not mix internal/reasoning parts into the user-facing fact-check.
        if part.get("thought"):
            continue
        value = part.get("text")
        if isinstance(value, str) and value.strip():
            text_parts.append(value)

    if text_parts:
        return "".join(text_parts).strip()

    hard_finish_reasons = {
        "SAFETY",
        "RECITATION",
        "BLOCKLIST",
        "PROHIBITED_CONTENT",
        "SPII",
    }
    retryable = finish_reason not in hard_finish_reasons

    usage = payload.get("usageMetadata") or {}
    prompt_tokens = usage.get("promptTokenCount")
    candidate_tokens = usage.get("candidatesTokenCount")
    thought_tokens = usage.get("thoughtsTokenCount")

    diagnostics = [f"finishReason={finish_reason}"]
    if finish_message:
        diagnostics.append(f"finishMessage={finish_message}")
    if prompt_tokens is not None:
        diagnostics.append(f"promptTokens={prompt_tokens}")
    if candidate_tokens is not None:
        diagnostics.append(f"candidateTokens={candidate_tokens}")
    if thought_tokens is not None:
        diagnostics.append(f"thoughtTokens={thought_tokens}")

    raise GeminiResponseError(
        f"{model_name} returned HTTP 200 but no usable text "
        f"({', '.join(diagnostics)}).",
        retryable=retryable,
    )


def _gemini_generation_config(model_name):
    """Return model-family-appropriate generation settings."""
    config = {
        "maxOutputTokens": 6144,
    }

    # Gemini 2.5 Flash can spend its output budget on internal thinking and has
    # historically produced occasional empty text responses. For this fallback model,
    # disable thinking so UVT prioritizes a usable fact-check response.
    if "gemini-2.5-flash" in model_name and "lite" not in model_name:
        config["thinkingConfig"] = {"thinkingBudget": 0}

    return config


def _urlopen_with_transient_retry(request, attempts=3, timeout=120, label="Gemini"):
    """Retry transient HTTP 429/503 responses with bounded exponential-style backoff.

    429 RESOURCE_EXHAUSTED can be temporary throttling or a real quota ceiling.
    503 UNAVAILABLE commonly means temporary backend/model capacity pressure.
    """
    delays = [5, 15, 30, 60]
    last_error = None

    for attempt in range(1, attempts + 1):
        try:
            return urllib.request.urlopen(request, timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503):
                raise

            detail, retry_after, message = _read_http_error(e)
            last_error = RuntimeError(detail)
            lowered = (message or "").lower()

            # A hard daily/project quota exhaustion will not be fixed by rapid retries.
            hard_quota = (
                e.code == 429
                and ("daily" in lowered or "quota" in lowered)
                and "rate" not in lowered
                and "temporar" not in lowered
            )
            if hard_quota:
                raise last_error

            if attempt >= attempts:
                raise last_error

            try:
                wait_seconds = max(1, int(float(retry_after))) if retry_after else delays[min(attempt - 1, len(delays) - 1)]
            except Exception:
                wait_seconds = delays[min(attempt - 1, len(delays) - 1)]

            print(
                f"[WARNING] {label} returned HTTP {e.code}. "
                f"Retrying in {wait_seconds}s ({attempt}/{attempts})..."
            )
            time.sleep(wait_seconds)

    if last_error:
        raise last_error
    raise RuntimeError("HTTP request failed without a captured error.")


# --- FACT CHECK PIPELINE ---

def fact_check_and_summarize(text, provider, config):
    result_dict = None
    try:
        print(f"\n[INFO] Connecting to Google Fact Check API...")
        safe_query = urllib.parse.quote(text[:200])
        gf_url = f"https://factchecktools.googleapis.com/v1alpha1/claims:search?query={safe_query}&key={config['Google_FactCheck_Key']}"
        
        # Note: If no matches are found, we still want the LLM to analyze the transcript.
        # So we pass the empty gf_resp directly into the prompt prompt.
        try:
            req = urllib.request.Request(gf_url)
            with urllib.request.urlopen(req) as response:
                gf_resp = json.loads(response.read().decode())
        except urllib.error.HTTPError as e:
             if e.code == 403:
                  print(f"\n[ERROR] Fact-check/Summary failed: HTTP Error 403: Forbidden")
                  print("[NOTICE] Your Google API key does not have the 'Fact Check Tools API' enabled.")
                  return None
             else:
                  gf_resp = {"error": str(e)}
        except Exception as e:
             gf_resp = {"error": str(e)}

        
        print(f"[INFO] Sending data to {provider} for analysis...")
        
        system_instruction = (
            "You are an expert analyst and fact-checker. You will be provided with a video TRANSCRIPT and Google FACT CHECK JSON data. "
            "If the Fact Check JSON data is empty, you must still fact-check the transcript yourself using your own knowledge.\n\n"
            "You MUST structure your response EXACTLY with the following Markdown headers:\n\n"
            "## 1. Fact-Check TL;DR\n"
            "(Provide a 3-5 bullet point summary of the fact-check findings here. Be explicit about whether you found matches in the Google Database or if you are using your own knowledge to fact-check)\n\n"
            "## 2. Detailed Fact-Check Analysis\n"
            "(Provide the full, deep-dive analysis comparing the transcript claims to the fact-check data here)\n\n"
            "## 3. Video Content TL;DR\n"
            "(Provide a 3-5 bullet point summary of what the video is actually about, ignoring veracity)"
        )

        prompt = f"SYSTEM: {system_instruction}\n\nTRANSCRIPT:\n{text[:3000]}\n\nFACT CHECK JSON:\n{json.dumps(gf_resp)[:1000]}"
        ai_response = ""
        
        if provider == "OpenAI / ChatGPT":
            model_to_use = get_latest_openai_model(config['OpenAI / ChatGPT'])
            print(f"[INFO] Using dynamic OpenAI model: {model_to_use}")
            req_data = json.dumps({"model": model_to_use, "messages": [{"role": "user", "content": prompt}]}).encode('utf-8')
            api_req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=req_data, headers={"Authorization": f"Bearer {config['OpenAI / ChatGPT']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['choices'][0]['message']['content']
                
        elif provider == "Anthropic / Claude":
            model_to_use = get_latest_anthropic_model(config['Anthropic / Claude'])
            print(f"[INFO] Using dynamic Anthropic model: {model_to_use}")
            req_data = json.dumps({"model": model_to_use, "max_tokens": 1024, "messages": [{"role": "user", "content": prompt}]}).encode('utf-8')
            api_req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=req_data, headers={"x-api-key": config['Anthropic / Claude'], "anthropic-version": "2023-06-01", "content-type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['content'][0]['text']
                
        elif provider == "Google / Gemini":
            model_candidates = get_gemini_model_candidates(config['Google / Gemini'])
            gemini_last_error = None

            for model_index, model_to_use in enumerate(model_candidates, start=1):
                print(
                    f"[INFO] Trying stable Gemini model: {model_to_use} "
                    f"({model_index}/{len(model_candidates)})"
                )

                request_payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "systemInstruction": {"parts": [{"text": system_instruction}]},
                    "generationConfig": _gemini_generation_config(model_to_use),
                }
                req_data = json.dumps(request_payload).encode("utf-8")

                url = (
                    "https://generativelanguage.googleapis.com/v1beta/"
                    f"{model_to_use}:generateContent?key={config['Google / Gemini']}"
                )

                # An HTTP 200 response can still contain no usable content.parts.
                # Give that model one clean re-request before moving to the next model.
                content_attempts = 2

                for content_attempt in range(1, content_attempts + 1):
                    api_req = urllib.request.Request(
                        url,
                        data=req_data,
                        headers={"Content-Type": "application/json"},
                    )

                    try:
                        with _urlopen_with_transient_retry(
                            api_req,
                            attempts=3,
                            timeout=120,
                            label=model_to_use,
                        ) as api_res:
                            res_json = json.loads(api_res.read().decode())

                        response_text = _extract_gemini_text(res_json, model_to_use)
                        ai_response += response_text

                        print(f"[INFO] Gemini request succeeded with: {model_to_use}")
                        gemini_last_error = None
                        break

                    except GeminiResponseError as e:
                        gemini_last_error = e

                        if e.retryable and content_attempt < content_attempts:
                            wait_seconds = 3
                            print(
                                f"[WARNING] {e} Retrying the same model in "
                                f"{wait_seconds}s ({content_attempt}/{content_attempts})..."
                            )
                            time.sleep(wait_seconds)
                            continue

                        # Explicit content/safety blocks are diagnostics, not capacity
                        # failures. Do not hop models merely to evade a provider block.
                        if not e.retryable:
                            raise

                        break

                    except RuntimeError as e:
                        gemini_last_error = e
                        error_text = str(e)

                        if "HTTP 429" in error_text or "HTTP 503" in error_text:
                            break
                        raise

                    except urllib.error.HTTPError as e:
                        detail, _, _ = _read_http_error(e)
                        gemini_last_error = RuntimeError(detail)

                        # 404/429/503 are model-specific availability/capacity cases.
                        if e.code in (404, 429, 503):
                            break
                        raise

                if ai_response:
                    break

                if model_index < len(model_candidates):
                    next_model = model_candidates[model_index]
                    print(
                        f"[WARNING] {model_to_use} did not produce a usable response. "
                        f"Falling back to {next_model}..."
                    )
                    continue

            if gemini_last_error is not None and not ai_response:
                raise gemini_last_error
                
        elif provider == "Perplexity AI / Perplexity":
            model_to_use = get_latest_perplexity_model()
            print(f"[INFO] Using Perplexity model: {model_to_use}")
            req_data = json.dumps({"model": model_to_use, "messages": [{"role": "system", "content": system_instruction}, {"role": "user", "content": f"TRANSCRIPT:\n{text[:3000]}\n\nFACT CHECK JSON:\n{json.dumps(gf_resp)[:1000]}"}]}).encode('utf-8')
            api_req = urllib.request.Request("https://api.perplexity.ai/chat/completions", data=req_data, headers={"Authorization": f"Bearer {config['Perplexity AI / Perplexity']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['choices'][0]['message']['content']

        elif provider == "xAI / Grok":
            model_to_use = get_latest_grok_model()
            print(f"[INFO] Using xAI model: {model_to_use}")
            req_data = json.dumps({"model": model_to_use, "messages": [{"role": "system", "content": system_instruction}, {"role": "user", "content": f"TRANSCRIPT:\n{text[:3000]}\n\nFACT CHECK JSON:\n{json.dumps(gf_resp)[:1000]}"}]}).encode('utf-8')
            api_req = urllib.request.Request("https://api.x.ai/v1/chat/completions", data=req_data, headers={"Authorization": f"Bearer {config['xAI / Grok']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['choices'][0]['message']['content']
            
        elif provider == "DeepSeek / DeepSeek":
            model_to_use = get_latest_deepseek_model()
            print(f"[INFO] Using DeepSeek model: {model_to_use}")
            req_data = json.dumps({"model": model_to_use, "messages": [{"role": "system", "content": system_instruction}, {"role": "user", "content": f"TRANSCRIPT:\n{text[:3000]}\n\nFACT CHECK JSON:\n{json.dumps(gf_resp)[:1000]}"}]}).encode('utf-8')
            api_req = urllib.request.Request("https://api.deepseek.com/chat/completions", data=req_data, headers={"Authorization": f"Bearer {config['DeepSeek / DeepSeek']}", "Content-Type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['choices'][0]['message']['content']
                
        elif provider == "Custom / Local":
            req_data = json.dumps({"model": "llama3", "prompt": prompt, "stream": False}).encode('utf-8')
            api_req = urllib.request.Request("http://127.0.0.1:11434/api/generate", data=req_data, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(api_req) as api_res:
                res_json = json.loads(api_res.read().decode())
                ai_response += res_json['response']
            
        result_dict = {"raw_data": gf_resp, "ai_summary": ai_response}
    except urllib.error.HTTPError as e:
        detail, _, _ = _read_http_error(e)
        if e.code == 403:
            print(f"\n[ERROR] Fact-check/Summary failed: {detail}")
            print("[NOTICE] Check the API key, project permissions, and whether the required Google API is enabled.")
        else:
            print(f"\n[ERROR] Fact-check/Summary failed: {detail}")
    except Exception as e:
        print(f"\n[ERROR] Fact-check/Summary failed: {e}")
    
    return result_dict

# --- CLI INTERACTIVE MENU ---

def interactive_menu():
    source = None
    try:
        while True:
            print("\n" + "="*40)
            print("  Universal Video Transcriber (UVT)")
            print("          Interactive Mode")
            print(f"            Version {VERSION}")
            print("="*40)
            print(" 1. Process a Video URL or Local File")
            print(" 2. Purge Saved Transcripts")
            print(" 3. Clear Whisper Cache")
            print(" 4. Reset Environment")
            print(" 0. Exit")
            print("="*40)
            
            choice = input("\n Select an option: ").strip()

            if choice == '1':
                source = input("\n [REQUIRED] Enter Video URL or Local Path:\n   > ").strip()
                while not source:
                    source = input("   [ERROR] Input cannot be blank. Enter URL/Path:\n   > ").strip()
                break
            elif choice == '2':
                purge_transcripts()
            elif choice == '3':
                clear_whisper_cache()
            elif choice == '4':
                reset_environment()
            elif choice == '0':
                print("\n[EXIT] Closing UVT.")
                sys.exit(0)
            else:
                print("\n[ERROR] Invalid selection. Please try again.")

    except KeyboardInterrupt:
        print("\n[ABORT] Menu exited by user.")
        sys.exit(0)
    except Exception as e:
        print(f"\n[ERROR] Interactive menu failed: {e}")
        sys.exit(1)
    
    return source

def print_widget_instructions():
    print(WIDGET_INSTRUCTIONS)

# --- MAIN ENGINE ---

def main():
    wake_lock_engaged = False
    try:
        epilog_text = "Run without arguments to launch the Interactive Menu.\n"
        if IS_TERMUX:
            epilog_text += WIDGET_INSTRUCTIONS

        parser = argparse.ArgumentParser(
            description=f"Universal Video Transcriber (UVT) v{VERSION}\nExtracts, transcribes, and fact-checks audio from video sources.",
            epilog=epilog_text,
            formatter_class=argparse.RawDescriptionHelpFormatter
        )
        parser.add_argument("source", nargs="?", help="[Optional] URL or local file path to process. If omitted, launches interactive menu.")
        parser.add_argument("-l", "--low-power", action="store_true", help="Use the 'tiny' AI model to save RAM/Battery.")
        parser.add_argument("-o", "--open", action="store_true", help="Automatically open the output file upon completion.")
        parser.add_argument("-r", "--reset", action="store_true", help="Safely wipes all configuration, keys, and temporary files.")
        parser.add_argument("-p", "--purge", action="store_true", help="Deletes all saved transcripts.")
        parser.add_argument("-c", "--clear-cache", action="store_true", help="Purges all cached Whisper models and pip packages.")
        parser.add_argument("--repair", action="store_true", help="Purges cache and forces clean reinstallation of dependencies.")
        
        args = parser.parse_args()

        if args.reset:
            reset_environment()
            
        if args.purge:
            purge_transcripts()
            sys.exit(0)

        # 1. Acquire Source
        is_interactive = False
        if not args.source:
            source = interactive_menu()
            is_interactive = True
        else:
            source = args.source

        # 2. Acquire Provider
        provider, config = manage_keys()

        # 3. Acquire Remaining Options
        if is_interactive:
            print("\n [OPTIONAL] Enable Low-Power Mode?")
            print("   (Uses 'tiny' AI model. Faster, uses less RAM/Battery)")
            lp_input = input("   Enable? [y/N (Default)]: ").strip().lower()
            low_power = (lp_input == 'y')

            print("\n [OPTIONAL] Automatically Open File?")
            print("   (Opens the generated Markdown file once processing is complete)")
            open_input = input("   Auto-Open? [y/N (Default)]: ").strip().lower()
            auto_open = (open_input == 'y')
        else:
            low_power = args.low_power
            auto_open = args.open

        if IS_TERMUX:
            subprocess.run("termux-wake-lock", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wake_lock_engaged = True
            print("[INFO] Background Wake Lock Engaged.")
        
        audio_file = get_audio(source)
        if not audio_file:
            print("[ERROR] Failed to obtain audio. Exiting.")
            sys.exit(1)

        stop_event = threading.Event()
        monitor_thread = threading.Thread(target=monitor_system, args=(stop_event,))
        monitor_thread.start()
        
        try:
            transcript = transcribe(audio_file, low_power)
        finally:
            stop_event.set()
            monitor_thread.join()

        if transcript:
            final_report = f"# UVT GENERATED REPORT\n"
            final_report += f"**Date:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            final_report += f"**Source:** {source}\n\n"
            final_report += f"---\n\n"

            analysis_failed = False
            if provider:
                results = fact_check_and_summarize(transcript, provider, config)
                if results:
                    final_report += f"{results['ai_summary']}\n\n"
                    final_report += f"---\n\n"
                else:
                    analysis_failed = True
                    final_report += "## Analysis Status\n"
                    final_report += "**AI fact-check/summarization failed.** The transcript was still generated successfully.\n\n---\n\n"
            else:
                final_report += f"*Notice: AI Analysis skipped by user.*\n\n---\n\n"

            # Always append the transcript as section 4
            final_report += f"## 4. Full Video Transcript\n"
            final_report += f"{transcript}\n"

            filename = f"UVT_Report_{datetime.now().strftime('%m%d_%H%M%S')}.md"
            save_path = os.path.join(BASE_OUT_DIR, filename)
            with open(save_path, "w", encoding="utf-8") as f:
                f.write(final_report)
            
            print(f"\n\n[SUCCESS] Final report: {save_path}")
            
            if IS_TERMUX:
                notification_title = "UVT Partial Success" if provider and analysis_failed else "UVT Complete"
                notification_text = (f"Transcript saved, but AI analysis failed: {filename}"
                                     if provider and analysis_failed else f"Report saved: {filename}")
                subprocess.run(["termux-notification", "-t", notification_title, "-c", notification_text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            elif IS_LINUX:
                try:
                    subprocess.run(["notify-send", "UVT Complete", f"Report saved: {filename}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except FileNotFoundError:
                    pass

            if auto_open:
                print(f"[INFO] Attempting to open {filename}...")
                if IS_TERMUX:
                    # 1.15.2: Utilize --send to push the file to external apps via Android Intent framework, 
                    # ensuring external apps have the read permissions required for private Termux storage.
                    subprocess.run(["termux-open", "--send", "--content-type", "text/markdown", save_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                elif IS_LINUX:
                    subprocess.run(["xdg-open", save_path], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    
        if IS_TERMUX and ("-h" in sys.argv or "--help" in sys.argv):
            print_widget_instructions()

    except KeyboardInterrupt:
        print("\n[ABORT] Process terminated by user.")
    except Exception as e:
        print(f"\n[FATAL] Script crashed in main block: {e}")
    finally:
        if IS_TERMUX and wake_lock_engaged:
            subprocess.run("termux-wake-unlock", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("[INFO] Wake Lock Released.")

if __name__ == "__main__":
    main()
