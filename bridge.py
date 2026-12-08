#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""HLS -> ADTS bridge for the MyGo Music "云听" radio plugin.

MyGo Music decodes AAC only as ADTS frames (the first byte of the stream must
be 0xFF 0xF1/0xF9). Cloud Radio (radio.cn) serves its live streams as HLS
playlists of MPEG-TS segments, which the player cannot open. This tiny bridge
pulls those segments, extracts the ADTS AAC frames from the TS packets and
serves them as one endless HTTP stream at http://127.0.0.1:<port>/live.aac.

Standard library only, no third-party packages. Cross-platform: any machine
with Python 3. Started by the plugin through host.spawn(); the plugin owns the
process and kills it when the listener switches stations.

Usage:
    python3 bridge.py --url "<signed m3u8 url>" --port 21345
"""

import argparse
import http.server
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import zipfile

REFERER = "https://www.radio.cn/"
USER_AGENT = "Mozilla/5.0 (compatible; MyGoMusic/1.0)"
HEALTH = b"cnradio-bridge-ok"

# MyGo Music's AAC player has a quirky output chain on some Windows machines:
# 22050 Hz ADTS streams decode to nothing and the player buffers forever, while
# 44100 Hz streams play fine (national stations are 44100, local and Ximalaya
# are 22050). When ffmpeg is available we transparently resample 22050 -> 44100
# before serving, so every station reaches the player at a rate it can handle.
ADTS_RATES = (96000, 88200, 64000, 48000, 44100, 32000, 24000,
              22050, 16000, 12000, 11025, 8000, 7350)
TARGET_RATE = 44100


def adts_rate(data):
    """Sample rate of the first ADTS frame in data, or 0 if not recognizable."""
    if len(data) < 7 or data[0] != 0xFF or (data[1] & 0xF6) != 0xF0:
        return 0
    idx = (data[2] >> 2) & 0x0F
    return ADTS_RATES[idx] if idx < len(ADTS_RATES) else 0


def find_ffmpeg(explicit=None):
    """Locate an ffmpeg binary: explicit arg, beside bridge.py, imageio-ffmpeg,
    or PATH. Returns the path or None.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    exe = os.path.join(here, "ffmpeg.exe")
    # The binary is shipped as ffmpeg.zip (GitHub rejects single files over
    # 100 MB). Unpack it once on first use, then use the extracted exe.
    if not os.path.isfile(exe) and os.name == "nt":
        zpath = os.path.join(here, "ffmpeg.zip")
        if os.path.isfile(zpath):
            try:
                with zipfile.ZipFile(zpath) as z:
                    z.extract("ffmpeg.exe", here)
            except Exception as exc:
                print("bridge: ffmpeg unpack failed: %s" % exc,
                      file=sys.stderr, flush=True)
    candidates = []
    if explicit:
        candidates.append(explicit)
    candidates += [os.path.join(here, "ffmpeg.exe"),
                   os.path.join(here, "ffmpeg")]
    # A bundled imageio-ffmpeg binary, if that package is installed.
    try:
        import imageio_ffmpeg
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    for c in candidates:
        if c and os.path.isfile(c):
            return c
    return None


class Resampler:
    """Streaming 22050 -> 44100 ADTS transcoder built on an ffmpeg subprocess.

    ffmpeg decodes AAC from stdin and re-encodes it as 44100 Hz / stereo ADTS
    on stdout. A reader thread drains stdout continuously so the encoder never
    blocks on a full pipe while we keep writing frames into it.
    """

    def __init__(self, ffmpeg):
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error",
               "-f", "aac", "-i", "pipe:0",
               "-ar", str(TARGET_RATE), "-ac", "2",
               "-c:a", "aac", "-b:a", "64k",
               "-f", "adts", "pipe:1"]
        self.proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, bufsize=0)
        self.q = queue.Queue()
        self.alive = True
        self.broken = False
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        try:
            while True:
                b = self.proc.stdout.read(4096)
                if not b:
                    break
                self.q.put(b)
        except Exception:
            pass

    def feed(self, data):
        """Push ADTS frames in, return whatever 44100 Hz frames came out."""
        if not data or self.broken:
            return b""
        try:
            self.proc.stdin.write(data)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            self.broken = True
            return b""
        out = bytearray()
        while True:
            try:
                out += self.q.get_nowait()
            except queue.Empty:
                break
        return bytes(out)

    def close(self):
        self.alive = False
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
        except Exception:
            pass


def http_get(url, timeout=12, referer=REFERER, user_agent=USER_AGENT):
    req = urllib.request.Request(url, headers={
        "User-Agent": user_agent,
        "Referer": referer,
        "Accept": "*/*",
    })
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read()


def read_playlist(url, referer=REFERER, user_agent=USER_AGENT):
    """Return (media_sequence, [absolute segment urls], target_duration)."""
    text = http_get(url, 10, referer=referer, user_agent=user_agent).decode("utf-8", "ignore")
    sequence, segments, target = 0, [], 10.0
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            try:
                sequence = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("#EXT-X-TARGETDURATION:"):
            try:
                target = float(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif not line.startswith("#"):
            segments.append(urllib.parse.urljoin(url, line))
    return sequence, segments, max(1.0, target)


class Demuxer:
    """Strip 188-byte MPEG-TS headers and emit complete ADTS AAC frames.

    ADTS frames can straddle a segment boundary, so the unfinished tail is
    carried into the next segment. PES headers and PCR/private data are skipped
    by scanning for the 0xFFF sync word rather than parsing PMT/PES.
    """

    def __init__(self):
        self.carry = bytearray()

    def feed(self, ts, strip_ts=True):
        if strip_ts:
            payload = bytearray()
            pos, size = 0, len(ts)
            while pos + 188 <= size:
                if ts[pos] != 0x47:
                    pos += 1
                    continue
                packet = ts[pos:pos + 188]
                pos += 188
                adaptation = (packet[3] >> 4) & 0x03
                offset = 4
                if adaptation & 0x02:  # adaptation field present
                    offset = 5 + packet[4]
                if (adaptation & 0x01) and offset < 188:  # payload present
                    payload += packet[offset:188]
        else:
            # 喜马拉雅 aac* segments are already raw ADTS frames; do not strip.
            payload = bytearray(ts)

        data = self.carry + payload
        self.carry = bytearray()
        out = bytearray()
        i, n = 0, len(data)
        while i + 7 <= n:
            if data[i] == 0xFF and (data[i + 1] & 0xF6) == 0xF0:
                length = ((data[i + 3] & 0x03) << 11) | (data[i + 4] << 3) | (data[i + 5] >> 5)
                if length < 7:
                    i += 1
                    continue
                if i + length > n:
                    break  # incomplete frame, keep for the next segment
                out += data[i:i + length]
                i += length
            else:
                i += 1
        self.carry += data[i:]
        if len(self.carry) > 65536:  # guard against a non-AAC / encrypted stream
            self.carry = self.carry[-8192:]
        return bytes(out)


class Handler(http.server.BaseHTTPRequestHandler):
    source_url = ""
    source_mode = "ts"  # "ts" = strip MPEG-TS; "aac" = raw ADTS segments
    source_referer = REFERER
    source_ua = USER_AGENT
    source_ffmpeg = None
    server_version = "CNRadioBridge/1.2"

    def log_message(self, fmt, *args):
        pass  # keep the plugin's stderr quiet

    def do_GET(self):
        if self.path.startswith("/health"):
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(HEALTH)))
            self.end_headers()
            self.wfile.write(HEALTH)
            return
        if not self.path.startswith("/live"):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "audio/aac")
        self.send_header("Cache-Control", "no-store, no-cache")
        self.send_header("Connection", "close")
        # No Content-Length: HTTP/1.0 clients read until the connection closes,
        # which is exactly what an endless radio stream wants.
        self.end_headers()
        try:
            self.pump()
        except (BrokenPipeError, ConnectionResetError, socket.timeout):
            pass  # listener stopped or switched stations
        except Exception as exc:
            print("bridge: %s" % exc, file=sys.stderr, flush=True)

    def pump(self):
        demux = Demuxer()
        strip_ts = (self.source_mode != "aac")
        played = set()
        backoff = 0
        resampler = None
        probe_done = False
        ffmpeg = self.source_ffmpeg
        try:
            while True:
                try:
                    sequence, segments, target = read_playlist(
                        self.source_url, referer=self.source_referer,
                        user_agent=self.source_ua)
                    backoff = 0
                except Exception as exc:
                    backoff = min(backoff + 1, 6)
                    print("bridge: playlist %s" % exc, file=sys.stderr, flush=True)
                    time.sleep(backoff)
                    continue

                fresh = [(sequence + i, url) for i, url in enumerate(segments)
                         if (sequence + i) not in played]
                if not played:  # first pass: start near live, don't dump the backlog
                    fresh = fresh[-1:]
                for number, segment in fresh:
                    try:
                        raw = http_get(segment, 15, referer=self.source_referer,
                                       user_agent=self.source_ua)
                    except Exception:
                        continue
                    frames = demux.feed(raw, strip_ts=strip_ts)
                    if frames:
                        # Probe the stream rate once; resample 22050 for MyGo's
                        # AAC player, which only starts on 44100 Hz streams.
                        if not probe_done:
                            probe_done = True
                            if adts_rate(frames) and adts_rate(frames) < TARGET_RATE and ffmpeg:
                                resampler = Resampler(ffmpeg)
                                print("bridge: resampling %d -> %d Hz via ffmpeg"
                                      % (adts_rate(frames), TARGET_RATE),
                                      file=sys.stderr, flush=True)
                        if resampler:
                            frames = resampler.feed(frames)
                        if frames:
                            self.wfile.write(frames)
                            self.wfile.flush()
                    played.add(number)

                if len(played) > 400:
                    played = set(sorted(played)[-200:])
                time.sleep(max(1.0, target / 2.0))
        finally:
            if resampler:
                resampler.close()


class Server(http.server.ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    parser = argparse.ArgumentParser(description="Internet radio HLS to ADTS bridge")
    parser.add_argument("--url", required=True, help="HLS playlist URL")
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--mode", choices=["ts", "aac"], default="ts",
                        help="ts = strip MPEG-TS headers (云听); aac = raw ADTS segments (喜马拉雅)")
    parser.add_argument("--referer", default=REFERER, help="Referer header for segment requests")
    parser.add_argument("--ffmpeg", default=None,
                        help="Path to ffmpeg for 22050->44100 resampling (auto-detected if omitted)")
    parser.add_argument("--no-resample", action="store_true",
                        help="Disable ffmpeg resampling (debug only)")
    args = parser.parse_args()
    Handler.source_url = args.url
    Handler.source_mode = args.mode
    Handler.source_referer = args.referer
    Handler.source_ffmpeg = None if args.no_resample else find_ffmpeg(args.ffmpeg)
    if args.mode == "aac":
        Handler.source_ua = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
                             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 "
                             "Mobile/15E148 Safari/604.1")
    server = Server((args.host, args.port), Handler)
    print("bridge: listening on %s:%d" % (args.host, args.port), file=sys.stderr, flush=True)
    try:
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
