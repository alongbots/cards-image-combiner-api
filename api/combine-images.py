from flask import Flask, request, send_file
from PIL import Image, ImageFile, ImageOps
import requests
import io
import tempfile
import os
import cv2
import numpy as np
from flask_cors import CORS
import urllib3
import time
import base64
import html
import re
from urllib.parse import urljoin, urlparse, unquote

try:
    import pillow_heif
    pillow_heif.register_heif_opener()
except ImportError:
    pass

try:
    import cairosvg
except ImportError:
    cairosvg = None

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
ImageFile.LOAD_TRUNCATED_IMAGES = True

app = Flask(__name__)
CORS(app)

# Configuration
BACKGROUND_IMAGE_PATH = "./Background_image/ALONGBOTS.jpg"
SPACING_PX = 20
HORIZONTAL_SPACING_PX = 14
VERTICAL_SPACING_PX = SPACING_PX
IMAGE_WIDTH_PX = 576
IMAGE_HEIGHT_PX = 756

# Add a realistic Browser Header to bypass blocks
HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8',
}

def extract_frame_from_video(video_content, ext=".webm"):
    """Saves video to a temp file and extracts the first frame."""
    # Detect true format via magic bytes
    if video_content.startswith(b'\x1a\x45\xdf\xa3'):
        candidates = [".webm", ".mkv", ".mp4"]
    elif len(video_content) > 12 and video_content[4:8] == b'ftyp':
        if video_content[8:12] in (b'avif', b'avis', b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1'):
            candidates = [".avif", ".heic", ".mp4", ".mov"]
        else:
            candidates = [".mp4", ".mov", ".m4v"]
    else:
        candidates = [ext, ".webm", ".mp4", ".avi", ".mov"]

    for suffix in candidates:
        temp_video_path = None
        try:
            # Write and CLOSE the file first so OpenCV can read it freely on Windows
            with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as temp_video:
                temp_video.write(video_content)
                temp_video.flush()
                temp_video_path = temp_video.name

            vidcap = cv2.VideoCapture(temp_video_path)
            success, image = vidcap.read()
            vidcap.release()
            
            if success and image is not None:
                image = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
                return Image.fromarray(image)
        except Exception as e:
            print(f"Error processing video frame ({suffix}): {e}")
        finally:
            if temp_video_path and os.path.exists(temp_video_path):
                try:
                    os.remove(temp_video_path)
                except Exception:
                    pass
    
    return None

def download_and_resize_image(url, max_retries=3):
    """Download an image or video frame and resize it with retries."""
    for attempt in range(max_retries):
        try:
            current_url = url.strip()
            if current_url.startswith('//'):
                current_url = 'https:' + current_url

            if current_url.lower().startswith('data:'):
                header, data_part = current_url.split(',', 1)
                if ';base64' in header.lower():
                    content = base64.b64decode(data_part)
                else:
                    content = unquote(data_part).encode('utf-8')
                content_type = header[5:].split(';', 1)[0].lower()
            else:
                # Build headers with domain-specific referer to bypass CDN anti-hotlinking
                req_headers = HEADERS.copy()
                if 'mazoku.cc' in current_url:
                    req_headers['Referer'] = 'https://mazoku.cc/'

                response = requests.get(current_url, headers=req_headers, stream=True, timeout=12, allow_redirects=True, verify=False)
                if response.status_code == 403:
                    req_headers['Referer'] = 'https://discord.com/'
                    response = requests.get(current_url, headers=req_headers, stream=True, timeout=12, allow_redirects=True, verify=False)
                if response.status_code == 403:
                    parsed = urlparse(current_url)
                    req_headers['Referer'] = f"{parsed.scheme}://{parsed.netloc}/"
                    response = requests.get(current_url, headers=req_headers, stream=True, timeout=12, allow_redirects=True, verify=False)
                response.raise_for_status()

                content = response.content
                content_type = response.headers.get('Content-Type', '').lower()

                # Resolve indirect image webpage links (e.g. og:image / twitter:image)
                if 'text/html' in content_type or content.lstrip()[:20].lower().startswith((b'<!doctype', b'<html')):
                    html_text = content.decode('utf-8', errors='ignore')
                    match = (
                        re.search(r'<meta[^>]+(?:property|name)=["\'](?:og:image|og:image:url|og:image:secure_url|twitter:image|twitter:image:src)["\'][^>]+content=["\']([^"\']+)["\']', html_text, re.IGNORECASE)
                        or re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+(?:property|name)=["\'](?:og:image|og:image:url|og:image:secure_url|twitter:image|twitter:image:src)["\']', html_text, re.IGNORECASE)
                        or re.search(r'<link[^>]+rel=["\']image_src["\'][^>]+href=["\']([^"\']+)["\']', html_text, re.IGNORECASE)
                    )
                    if match:
                        resolved_url = urljoin(response.url, html.unescape(match.group(1).strip()))
                        if resolved_url.startswith('//'):
                            resolved_url = 'https:' + resolved_url
                        if resolved_url.lower().startswith('data:'):
                            header, data_part = resolved_url.split(',', 1)
                            content = base64.b64decode(data_part) if ';base64' in header.lower() else unquote(data_part).encode('utf-8')
                            content_type = header[5:].split(';', 1)[0].lower()
                        else:
                            current_url = resolved_url
                            response = requests.get(current_url, headers=req_headers, stream=True, timeout=12, allow_redirects=True, verify=False)
                            response.raise_for_status()
                            content = response.content
                            content_type = response.headers.get('Content-Type', '').lower()

            if cairosvg is not None and ('svg' in content_type or current_url.lower().split('?')[0].endswith('.svg') or content.lstrip()[:100].lower().startswith((b'<svg', b'<?xml'))):
                if b'<svg' in content[:1024].lower():
                    try:
                        content = cairosvg.svg2png(bytestring=content)
                    except Exception:
                        pass

            img = None

            # 1. Try opening as a standard image / animated GIF via PIL (preserves transparency)
            try:
                pil_img = Image.open(io.BytesIO(content))
                pil_img.seek(0)
                try:
                    pil_img = ImageOps.exif_transpose(pil_img)
                except Exception:
                    pass
                img = pil_img.convert("RGBA")
            except Exception:
                img = None

            # 2. Try decoding with OpenCV if PIL failed
            if img is None:
                try:
                    nparr = np.frombuffer(content, np.uint8)
                    cv_img = cv2.imdecode(nparr, cv2.IMREAD_UNCHANGED)
                    if cv_img is not None:
                        if cv_img.dtype == np.uint16:
                            cv_img = (cv_img / 256).astype(np.uint8)
                        if len(cv_img.shape) == 2:
                            img = Image.fromarray(cv2.cvtColor(cv_img, cv2.COLOR_GRAY2RGBA))
                        elif cv_img.shape[2] == 4:
                            img = Image.fromarray(cv2.cvtColor(cv_img, cv2.COLOR_BGRA2RGBA))
                        else:
                            img = Image.fromarray(cv2.cvtColor(cv_img, cv2.COLOR_BGR2RGBA))
                except Exception:
                    img = None

            # 3. Extract as video (handles WebM/MP4 masked as .gif/.png)
            if img is None:
                ext = os.path.splitext(current_url.lower().split('?')[0])[1] or '.webm'
                img = extract_frame_from_video(content, ext)
                if img:
                    img = img.convert("RGBA")

            if img:
                resized_img = img.resize((IMAGE_WIDTH_PX, IMAGE_HEIGHT_PX), Image.Resampling.LANCZOS)
                return resized_img
                
        except Exception as e:
            print(f"Attempt {attempt + 1} failed downloading or processing {url}: {e}")
            if attempt < max_retries - 1:
                time.sleep(1)
    return None

def create_image_grid(image_urls, rows, cols, horizontal_spacing, vertical_spacing):
    total_width = cols * IMAGE_WIDTH_PX + (cols - 1) * horizontal_spacing
    total_height = rows * IMAGE_HEIGHT_PX + (rows - 1) * vertical_spacing

    # Try to load background, otherwise create a transparent one
    try:
        if os.path.exists(BACKGROUND_IMAGE_PATH):
            background = Image.open(BACKGROUND_IMAGE_PATH).convert("RGBA")
            background = background.resize((total_width, total_height))
        else:
            background = Image.new("RGBA", (total_width, total_height), (0, 0, 0, 0))
    except Exception:
        background = Image.new("RGBA", (total_width, total_height), (0, 0, 0, 0))

    grid_image = background

    for idx, url in enumerate(image_urls):
        if idx >= rows * cols:
            break
        
        img = download_and_resize_image(url)
        if img:
            row, col = divmod(idx, cols)
            x_offset = col * (IMAGE_WIDTH_PX + horizontal_spacing)
            y_offset = row * (IMAGE_HEIGHT_PX + vertical_spacing)
            grid_image.paste(img, (x_offset, y_offset), img)

    return grid_image

@app.route('/api/combine-images', methods=['GET'])
def combine_images():
    # Supports up to 12 images via pic1, pic2...
    image_urls = [request.args.get(f'pic{i}') for i in range(1, 13)]
    image_urls = [url for url in image_urls if url]

    if not image_urls:
        return "No images provided", 400

    # Grid logic: you can adjust rows/cols based on len(image_urls)
    rows, cols = 4, 3 
    grid_image = create_image_grid(image_urls, rows, cols, HORIZONTAL_SPACING_PX, VERTICAL_SPACING_PX)

    # Save to memory instead of a physical file for faster response
    img_io = io.BytesIO()
    grid_image.save(img_io, 'PNG')
    img_io.seek(0)

    return send_file(img_io, mimetype='image/png')

if __name__ == '__main__':
    app.run(debug=True, port=5000)
