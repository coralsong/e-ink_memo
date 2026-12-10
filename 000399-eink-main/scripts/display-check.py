#!/usr/bin/env python3
"""Detect the actual panel; optionally refresh it with a simple colour test."""
import argparse
import socket
from inky.auto import auto
from PIL import Image, ImageDraw, ImageFont

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('--show', action='store_true', help='Refresh the physical display')
args = parser.parse_args()
display = auto(verbose=True)
width, height = display.resolution
print(f'Driver: {type(display).__module__}; resolution: {width}x{height}', flush=True)
if args.show:
    image = Image.new('RGB', (width, height), 'white')
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=max(18, width // 18))
    draw.text((width // 16, height // 8), 'Hello, Inky!', font=font, fill='black')
    small = ImageFont.load_default(size=max(12, width // 32))
    draw.text((width // 16, height // 3), f'{socket.gethostname()} / {width} x {height}', font=small, fill='black')
    colors = ['black', 'red', '#e8a000', 'yellow', 'green', 'blue']
    for i, color in enumerate(colors):
        draw.rectangle((i * width // 6, height * 2 // 3, (i + 1) * width // 6 - 1, height - 1), fill=color)
    display.set_image(image)
    print('Refreshing display. Wait for the full refresh to finish.', flush=True)
    display.show()
    print('Driver finished the refresh. Check the physical panel.', flush=True)
