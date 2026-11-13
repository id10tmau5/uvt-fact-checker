#!/bin/bash
INPUT_JSON=$(termux-dialog text -i "Paste Video URL here..." -t "UVT Quick Check")
if [ -z "$INPUT_JSON" ]; then
    termux-toast "UVT Canceled: No input provided."
    exit 0
fi
URL=$(python -c "import sys, json; print(json.loads(sys.argv[1]).get('text', ''))" "$INPUT_JSON")
if [ -n "$URL" ]; then
    termux-toast "Starting UVT Processing..."
    python /data/data/com.termux/files/home/universal_video_transcriber.py "$URL"
else
    termux-toast "UVT Canceled: No URL provided."
fi
