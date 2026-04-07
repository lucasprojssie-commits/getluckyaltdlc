#!/usr/bin/env python3
"""
JDN Dance Modder — Ferramenta completa para moddar danças do Just Dance Now
===========================================================================

COMO FUNCIONA:
  O JDN carrega cada dança como stream HLS (arquivos .ts + .m3u8) de um CDN.
  A URL da dança contém um HASH único por música (ex: 3fd9553f41b2aa7f.m3u8).
  
  Esta ferramenta faz duas coisas:
    1. Converte qualquer vídeo seu para o formato HLS do JDN
    2. Sobe um servidor local que intercepta as requisições e serve seu vídeo

FLUXO COMPLETO:
  Passo 1 — Descobrir o hash da música:
    python3 jdn_dance_modder.py --sniff

  Passo 2 — Converter seu vídeo:
    python3 jdn_dance_modder.py --convert meu_video.mp4 --hash 3fd9553f41b2aa7f

  Passo 3 — Exportar para servidor estático (Neocities):
    python3 jdn_dance_modder.py --export --hash 3fd9553f41b2aa7f

  Passo 4 — (Opcional) Upload automático para Neocities:
    export NEOCITIES_API_KEY="sua_chave"
    python3 jdn_dance_modder.py --upload-neocities meusite --hash 3fd9553f41b2aa7f

  Passo 5 — No navegador, instalar a extensão "Requestly" e redirecionar:
    CDN URL  →  http://localhost:8765/   (se usar servidor local)
    ou para Neocities: https://meusite.neocities.org/hash/

Dependências: ffmpeg no PATH, requests (opcional para upload)
"""

import argparse
import http.server
import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote
import urllib.request

# ─── Cores ───────────────────────────────────────────────────
R="\033[31m"; G="\033[32m"; Y="\033[33m"; B="\033[34m"; M="\033[35m"; C="\033[36m"; W="\033[0m"
def info(m): print(f"{C}[INFO]{W}  {m}")
def ok(m):   print(f"{G}[ OK ]{W}  {m}")
def warn(m): print(f"{Y}[WARN]{W}  {m}")
def err(m):  print(f"{R}[ERR ]{W}  {m}", file=sys.stderr)
def head(m): print(f"\n{M}{'═'*60}{W}\n{M}  {m}{W}\n{M}{'═'*60}{W}")

# ─── Diretório de mods ────────────────────────────────────────
MODS_DIR = Path("./jdn_mods")

# ─────────────────────────────────────────────────────────────
#  PASSO 1 — SNIFFER: detecta o hash da música em tempo real
# ─────────────────────────────────────────────────────────────

SNIFFER_HTML = """<!DOCTYPE html>
<html lang="pt-BR">
<head>
<meta charset="UTF-8">
<title>JDN Hash Sniffer</title>
<style>
  body { font-family: monospace; background: #1a0035; color: #fff; padding: 20px; }
  h1   { color: #c084fc; }
  .hash { 
    display: inline-block; padding: 8px 16px; background: #40005f; 
    border-radius: 6px; margin: 4px; cursor: pointer; font-size: 1.1em;
    border: 1px solid #7c3aed;
  }
  .hash:hover { background: #7c3aed; }
  #log { background: #0a0020; padding: 16px; border-radius: 8px; max-height: 400px; overflow-y: auto; }
  .url { color: #86efac; font-size: 0.85em; word-break: break-all; }
  .ts  { color: #fbbf24; font-size: 0.8em; }
  button { background: #7c3aed; color: white; border: none; padding: 10px 20px; 
           border-radius: 6px; cursor: pointer; font-size: 1em; margin: 8px 4px; }
  button:hover { background: #6d28d9; }
  .instructions { background: #0f1629; border: 1px solid #3b82f6; border-radius: 8px; padding: 16px; margin: 16px 0; }
  code { background: #1e293b; padding: 2px 6px; border-radius: 3px; color: #93c5fd; }
</style>
</head>
<body>
<h1>🎮 JDN Hash Sniffer</h1>

<div class="instructions">
  <b>Como usar:</b><br>
  1. Instale a extensão <a href="https://requestly.com" style="color:#93c5fd" target="_blank">Requestly</a> no Chrome/Firefox<br>
  2. Crie uma regra de <b>Redirect</b>: <code>*.justdancenow.com/*</code> → <code>http://localhost:8765/proxy?url=$url</code><br>
  3. Abra o JDN e entre em uma música<br>
  4. Os hashes aparecem aqui automaticamente
</div>

<h2>Hashes detectados:</h2>
<div id="hashes"></div>

<h2>Log de requisições:</h2>
<div id="log"><em style="color:#666">Aguardando requisições...</em></div>

<script>
const seen = new Set();
const seenHashes = new Set();

async function poll() {
  try {
    const r = await fetch('/api/log');
    const data = await r.json();
    
    const log = document.getElementById('log');
    const hashDiv = document.getElementById('hashes');
    
    data.forEach(entry => {
      if (!seen.has(entry.url)) {
        seen.add(entry.url);
        const d = document.createElement('div');
        d.className = entry.url.endsWith('.ts') ? 'ts' : 'url';
        d.textContent = entry.url;
        log.prepend(d);
        
        // Detectar hashes de m3u8 master
        const m = entry.url.match(/\\/([a-f0-9]{16,})\\.m3u8/);
        if (m && !seenHashes.has(m[1])) {
          seenHashes.add(m[1]);
          const btn = document.createElement('span');
          btn.className = 'hash';
          btn.textContent = m[1] + '.m3u8';
          btn.title = 'Clique para copiar';
          btn.onclick = () => { 
            navigator.clipboard.writeText(m[1]); 
            btn.style.background = '#16a34a';
            setTimeout(() => btn.style.background = '', 1000);
          };
          hashDiv.appendChild(btn);
        }
      }
    });
  } catch(e) {}
  setTimeout(poll, 500);
}
poll();
</script>
</body>
</html>"""


# ─────────────────────────────────────────────────────────────
#  PASSO 2 — CONVERTER vídeo para HLS no formato JDN
# ─────────────────────────────────────────────────────────────

# Especificações exatas extraídas dos .ts originais do JDN:
JDN_PROFILES = {
    "4m": {"res": "1280x720",  "vbr": "5000k", "maxrate": "6000k", "bufsize": "8000k"},
    "2m": {"res": "848x476",   "vbr": "2500k", "maxrate": "3200k", "bufsize": "4500k"},
    "1m": {"res": "416x234",   "vbr": "1000k", "maxrate": "1500k", "bufsize": "2000k"},
}

def convert_video(
    source: Path,
    dance_hash: str,
    output_dir: Path,
    profiles: list[str] = ["4m", "2m", "1m"],
    segment_duration: float = 10.8,
) -> bool:
    """
    Converte source_video para HLS no formato JDN.
    Gera: output_dir/{hash}/Xm.m3u8 + Xm00000.ts, Xm00001.ts, ...
    """
    head(f"Convertendo: {source.name}")
    
    if not source.exists():
        err(f"Arquivo não encontrado: {source}")
        return False
    if not shutil.which("ffmpeg"):
        err("ffmpeg não encontrado! Instale: sudo apt install ffmpeg")
        return False

    dance_dir = output_dir / dance_hash
    dance_dir.mkdir(parents=True, exist_ok=True)
    info(f"Hash da dança: {dance_hash}")
    info(f"Saída em:      {dance_dir}")

    # Converter para cada qualidade
    for profile_name in profiles:
        prof = JDN_PROFILES[profile_name]
        res = prof["res"]
        w, h = res.split("x")
        prefix = profile_name  # "4m", "2m", "1m"
        
        playlist  = dance_dir / f"{prefix}.m3u8"
        seg_tmpl  = str(dance_dir / f"{prefix}%05d.ts")
        
        info(f"\n  ► Qualidade {profile_name}: {res} @ {prof['vbr']}")
        
        cmd = [
            "ffmpeg", "-y",
            "-i", str(source),
            # Vídeo
            "-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
            "-c:v", "libx264",
            "-profile:v", "main",
            "-level", "3.1",
            "-b:v", prof["vbr"],
            "-maxrate", prof["maxrate"],
            "-bufsize", prof["bufsize"],
            "-x264-params", "keyint=25:min-keyint=25:scenecut=0",
            "-r", "25",
            "-pix_fmt", "yuv420p",
            # Áudio
            "-c:a", "aac",
            "-b:a", "192k",
            "-ar", "44100",
            "-ac", "2",
            # HLS output
            "-f", "hls",
            "-hls_time", str(segment_duration),
            "-hls_segment_type", "mpegts",
            "-hls_segment_filename", seg_tmpl,
            "-hls_list_size", "0",
            "-hls_flags", "independent_segments",
            str(playlist),
        ]
        
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            err(f"ffmpeg falhou para {profile_name}:")
            print(result.stderr[-1500:])
            return False
        
        # Contar segmentos gerados
        segs = list(dance_dir.glob(f"{prefix}*.ts"))
        total_size = sum(s.stat().st_size for s in segs) // 1024 // 1024
        ok(f"  {len(segs)} segmentos gerados ({total_size} MB)")

    # Gerar master playlist
    _write_master_playlist(dance_dir, dance_hash, profiles)
    
    # Salvar metadados
    meta = {"hash": dance_hash, "source": str(source), "profiles": profiles, "segment_duration": segment_duration}
    (dance_dir / "meta.json").write_text(json.dumps(meta, indent=2))
    
    ok(f"\nDança pronta em: {dance_dir}")
    _print_requestly_rule(dance_hash)
    return True


def _write_master_playlist(dance_dir: Path, dance_hash: str, profiles: list[str]):
    """Gera o arquivo master m3u8 igual ao original do JDN."""
    lines = ["#EXTM3U"]
    codecs = 'avc1.4d001f,mp4a.40.2'
    for p in profiles:
        prof = JDN_PROFILES[p]
        bw   = int(prof["vbr"].replace("k", "")) * 1000
        res  = prof["res"]
        lines.append(f'#EXT-X-STREAM-INF:PROGRAM-ID=1,BANDWIDTH={bw},RESOLUTION={res},CODECS="{codecs}"')
        lines.append(f'{p}.m3u8')
    master = dance_dir / f"{dance_hash}.m3u8"
    master.write_text("\n".join(lines) + "\n")
    ok(f"Master playlist: {master.name}")


def _print_requestly_rule(dance_hash: str):
    """Imprime instrução de configuração da extensão."""
    print(f"""
{Y}╔══════════════════════════════════════════════════════╗
║  Configure o Requestly com esta regra de redirecionamento:
╚══════════════════════════════════════════════════════╝{W}

  Tipo:      Redirect Request
  Source:    *justdancenow.com*{dance_hash}*
  Destino:   http://localhost:8765/{dance_hash}/$1

  OU mais amplo (todas as danças modadas):
  Source:    *justdancenow.com*
  Destino:   http://localhost:8765/proxy?url=$url

Depois rode:  {G}python3 jdn_dance_modder.py --serve{W}
""")

def _print_remote_rule(dance_hash: str, site: str):
    print(f"""
{Y}╔══════════════════════════════════════════════════════╗
║  Para usar com Neocities (ou qualquer servidor HTTP):
╚══════════════════════════════════════════════════════╝{W}

  1. Envie a pasta ./jdn_mods_export/{dance_hash}/ para seu site:
     https://{site}.neocities.org/{dance_hash}/

  2. Configure o Requestly com esta regra:
     Tipo:      Redirect Request
     Source:    *justdancenow.com*{dance_hash}*
     Destino:   https://{site}.neocities.org/{dance_hash}/$1

  3. Jogue normalmente – seu vídeo será carregado do servidor remoto.
""")


# ─────────────────────────────────────────────────────────────
#  EXPORT E UPLOAD
# ─────────────────────────────────────────────────────────────

def export_mod(dance_hash: str, mods_dir: Path, output_dir: Path):
    """Copia os arquivos do mod para uma pasta organizada para upload."""
    src = mods_dir / dance_hash
    if not src.exists():
        err(f"Mod não encontrado: {src}")
        return False

    dest = output_dir / dance_hash
    dest.mkdir(parents=True, exist_ok=True)

    # Copiar todos os arquivos .ts e .m3u8
    for ext in ["*.ts", "*.m3u8"]:
        for f in src.glob(ext):
            shutil.copy2(f, dest / f.name)

    # Gerar um arquivo index.html simples para teste
    index = dest / "index.html"
    with open(index, "w", encoding="utf-8") as f:
        f.write(f"""<!DOCTYPE html>
<html>
<head><title>Mod {dance_hash}</title></head>
<body>
<h1>Mod {dance_hash}</h1>
<p>Arquivos disponíveis:</p>
<ul>
""")
        for fname in sorted(dest.iterdir()):
            if fname.suffix in [".ts", ".m3u8"]:
                f.write(f'<li><a href="{fname.name}">{fname.name}</a></li>\n')
        f.write("</ul></body></html>")

    ok(f"Mod exportado para: {dest}")
    return True


def upload_to_neocities(dance_hash: str, mods_dir: Path, site: str, api_key: str = None):
    """Envia os arquivos do mod para o Neocities usando a API."""
    try:
        import requests
    except ImportError:
        err("A biblioteca 'requests' é necessária para upload. Instale com: pip install requests")
        return False

    if not api_key:
        api_key = os.environ.get("NEOCITIES_API_KEY")
        if not api_key:
            err("API key não encontrada. Defina NEOCITIES_API_KEY no ambiente ou passe como argumento.")
            return False

    src = mods_dir / dance_hash
    if not src.exists():
        err(f"Mod não encontrado: {src}")
        return False

    url = f"https://{site}.neocities.org/api/upload"
    headers = {"Authorization": f"Bearer {api_key}"}

    files = []
    for ext in ["*.ts", "*.m3u8"]:
        for f in src.glob(ext):
            files.append(("file", (f"{dance_hash}/{f.name}", open(f, "rb"), "application/octet-stream")))

    if not files:
        warn("Nenhum arquivo para enviar.")
        return False

    info(f"Enviando {len(files)} arquivos para {site}.neocities.org...")
    try:
        response = requests.post(url, headers=headers, files=files)
        if response.status_code == 200:
            ok("Upload concluído!")
            _print_remote_rule(dance_hash, site)
            return True
        else:
            err(f"Falha no upload: {response.text}")
            return False
    except Exception as e:
        err(f"Erro de conexão: {e}")
        return False


# ─────────────────────────────────────────────────────────────
#  PASSO 3 — SERVIDOR LOCAL
# ─────────────────────────────────────────────────────────────

request_log: list[dict] = []
_log_lock = threading.Lock()


class JDNRequestHandler(http.server.BaseHTTPRequestHandler):
    """
    Servidor HTTP que serve os mods e também funciona como proxy reverso.
    
    Rotas:
      GET /                       → painel web (sniffer + status)
      GET /api/log                → log de requisições (JSON)
      GET /api/mods               → lista de mods instalados (JSON)
      GET /{hash}/{file}          → serve segmento do mod local
      GET /proxy?url={cdn_url}    → proxy reverso (captura hashes e serve mod se disponível)
    """
    
    def log_message(self, fmt, *args):
        pass  # Silenciar log padrão

    def do_GET(self):
        path = self.path.split("?")[0]
        
        try:
            if path == "/" or path == "/sniffer":
                self._serve_html(SNIFFER_HTML)
            elif path == "/api/log":
                self._serve_json(request_log[-200:])
            elif path == "/api/mods":
                self._serve_json(self._list_mods())
            elif path.startswith("/proxy"):
                self._handle_proxy()
            elif path.count("/") >= 2:
                self._serve_mod_file(path)
            else:
                self._serve_404()
        except Exception as e:
            self.send_error(500, str(e))

    def _serve_html(self, html: str):
        data = html.encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _serve_json(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(data)

    def _serve_404(self):
        self.send_error(404, "Not found")

    def _serve_mod_file(self, path: str):
        """Serve um arquivo de mod local: /hash/arquivo.ts ou /hash/arquivo.m3u8"""
        parts  = path.lstrip("/").split("/", 1)
        if len(parts) < 2:
            return self._serve_404()
        
        dance_hash, filename = parts[0], parts[1]
        file_path = MODS_DIR / dance_hash / filename
        
        if not file_path.exists():
            warn(f"Mod não encontrado: {file_path}")
            return self._serve_404()
        
        data = file_path.read_bytes()
        
        # Reescrever m3u8 para apontar para localhost
        if filename.endswith(".m3u8"):
            content = data.decode()
            content = re.sub(
                r'^([^#].+\.(?:ts|m3u8))$',
                lambda m: f"http://localhost:8765/{dance_hash}/{m.group(1)}",
                content,
                flags=re.MULTILINE,
            )
            data = content.encode()
            ctype = "application/vnd.apple.mpegurl"
        elif filename.endswith(".ts"):
            ctype = "video/mp2t"
        else:
            ctype = "application/octet-stream"
        
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)
        
        info(f"Serviu mod: {dance_hash}/{filename} ({len(data)//1024} KB)")

    def _handle_proxy(self):
        """
        Proxy reverso: captura requisições reais do JDN,
        loga os hashes, e serve mod local se disponível.
        """
        qs = parse_qs(self.path.split("?", 1)[1] if "?" in self.path else "")
        orig_url = unquote(qs.get("url", [""])[0])
        
        if not orig_url:
            return self._serve_404()
        
        # Logar a requisição
        with _log_lock:
            request_log.append({"url": orig_url, "ts": time.time()})
        
        info(f"Proxy: {orig_url}")
        
        # Extrair hash se for m3u8
        hash_m = re.search(r'/([a-f0-9]{16,})\.m3u8', orig_url)
        if hash_m:
            dance_hash = hash_m.group(1)
            mod_file   = MODS_DIR / dance_hash / f"{dance_hash}.m3u8"
            if mod_file.exists():
                ok(f"Mod ativo para hash: {dance_hash}")
                return self._serve_mod_file(f"/{dance_hash}/{dance_hash}.m3u8")
        
        # Checar se é segmento .ts de uma dança modada
        ts_m = re.search(r'/([a-f0-9]{16,})/([a-z0-9]+\.(?:ts|m3u8))', orig_url)
        if ts_m:
            dance_hash = ts_m.group(1)
            filename   = ts_m.group(2)
            mod_file   = MODS_DIR / dance_hash / filename
            if mod_file.exists():
                return self._serve_mod_file(f"/{dance_hash}/{filename}")
        
        # Sem mod — fazer proxy para o CDN original
        try:
            req = urllib.request.Request(
                orig_url,
                headers={"User-Agent": "Mozilla/5.0", "Origin": "https://justdancenow.com"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read()
                ctype = resp.headers.get("Content-Type", "application/octet-stream")
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
        except Exception as e:
            warn(f"Proxy falhou para {orig_url}: {e}")
            self._serve_404()

    def _list_mods(self) -> list[dict]:
        mods = []
        if MODS_DIR.exists():
            for d in sorted(MODS_DIR.iterdir()):
                if d.is_dir():
                    meta_f = d / "meta.json"
                    meta   = json.loads(meta_f.read_text()) if meta_f.exists() else {}
                    segs   = list(d.glob("*.ts"))
                    mods.append({
                        "hash": d.name,
                        "source": meta.get("source", "?"),
                        "profiles": meta.get("profiles", []),
                        "segments": len(segs),
                        "size_mb": sum(s.stat().st_size for s in segs) // 1024 // 1024,
                    })
        return mods


def run_server(port: int = 8765):
    """Sobe o servidor local e exibe instruções."""
    head(f"JDN Mod Server — localhost:{port}")
    
    # Listar mods instalados
    mods = []
    if MODS_DIR.exists():
        for d in MODS_DIR.iterdir():
            if d.is_dir() and any(d.glob("*.ts")):
                mods.append(d.name)
    
    if mods:
        ok(f"Mods instalados: {len(mods)}")
        for m in mods:
            print(f"    🎮  {m}")
    else:
        warn("Nenhum mod instalado ainda.")
        print(f"    Use: python3 jdn_dance_modder.py --convert video.mp4 --hash HASH")
    
    print(f"""
{C}Painel web:{W}     http://localhost:{port}/
{C}Hash Sniffer:{W}  http://localhost:{port}/sniffer

{Y}Configure o Requestly:{W}
  Tipo:     Redirect Request
  Source:   Contains  justdancenow.com  (tipo: URL)
  Destino:  http://localhost:{port}/proxy?url={{{{url}}}}

{Y}Alternativa sem extensão — Hosts file (Windows):{W}
  Adicione em C:\\Windows\\System32\\drivers\\etc\\hosts:
  127.0.0.1  jdn-sneakpeak.justdancenow.com
  (mas precisará de HTTPS — mais complexo)

Pressione Ctrl+C para parar.
""")
    
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("", port), JDNRequestHandler) as httpd:
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nServidor encerrado.")


# ─────────────────────────────────────────────────────────────
#  UTILITÁRIOS
# ─────────────────────────────────────────────────────────────

def cmd_list_mods():
    head("Mods instalados")
    if not MODS_DIR.exists() or not any(MODS_DIR.iterdir()):
        warn("Nenhum mod encontrado em ./jdn_mods/")
        return
    for d in sorted(MODS_DIR.iterdir()):
        if not d.is_dir():
            continue
        meta_f = d / "meta.json"
        meta   = json.loads(meta_f.read_text()) if meta_f.exists() else {}
        segs   = list(d.glob("*.ts"))
        size   = sum(s.stat().st_size for s in segs) // 1024 // 1024
        print(f"\n{G}▸ {d.name}{W}")
        print(f"  Fonte:     {meta.get('source', '?')}")
        print(f"  Qualidades: {', '.join(meta.get('profiles', ['?']))}")
        print(f"  Segmentos:  {len(segs)} ({size} MB)")
        # Listar playlists
        for m3u in sorted(d.glob("*.m3u8")):
            print(f"  Playlist:   {m3u.name}")


def cmd_import_zip(zip_path: Path, dance_hash: str):
    """Importa segmentos .ts de um ZIP já capturado."""
    import zipfile
    head(f"Importando ZIP: {zip_path.name}")
    
    dest = MODS_DIR / dance_hash
    dest.mkdir(parents=True, exist_ok=True)
    
    with zipfile.ZipFile(zip_path) as z:
        for member in z.namelist():
            fname = Path(member).name
            if fname.endswith(".ts") or fname.endswith(".m3u8"):
                out = dest / fname
                with z.open(member) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                info(f"  → {fname}")
    
    meta = {"hash": dance_hash, "source": str(zip_path), "profiles": ["4m"], "imported": True}
    (dest / "meta.json").write_text(json.dumps(meta, indent=2))
    ok(f"ZIP importado em: {dest}")
    _print_requestly_rule(dance_hash)


# ─────────────────────────────────────────────────────────────
#  MAIN
# ─────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="JDN Dance Modder — Modda as danças do Just Dance Now",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Exemplos:
  # Converter um vídeo para o formato JDN
  python3 jdn_dance_modder.py --convert meu_video.mp4 --hash 3fd9553f41b2aa7f

  # Converter só a melhor qualidade (mais rápido)
  python3 jdn_dance_modder.py --convert meu_video.mp4 --hash 3fd9553f41b2aa7f --profiles 4m

  # Importar ZIP já capturado (sem re-encodar)
  python3 jdn_dance_modder.py --import-zip 4m00014.zip --hash 3fd9553f41b2aa7f

  # Exportar mod para pasta pronta para upload (Neocities, etc)
  python3 jdn_dance_modder.py --export --hash 3fd9553f41b2aa7f

  # Fazer upload direto para Neocities (requer requests e API key)
  export NEOCITIES_API_KEY="sua_chave"
  python3 jdn_dance_modder.py --upload-neocities meusite --hash 3fd9553f41b2aa7f

  # Subir servidor + sniffer
  python3 jdn_dance_modder.py --serve

  # Listar mods instalados
  python3 jdn_dance_modder.py --list
        """,
    )
    
    parser.add_argument("--convert",    metavar="VIDEO",  help="Vídeo de entrada para converter")
    parser.add_argument("--hash",       metavar="HASH",   help="Hash da dança alvo (ex: 3fd9553f41b2aa7f)")
    parser.add_argument("--profiles",   nargs="+",        default=["4m", "2m", "1m"],
                        choices=["4m", "2m", "1m"],      help="Qualidades a gerar (default: todas)")
    parser.add_argument("--import-zip", metavar="ZIP",    dest="import_zip",
                        help="Importar ZIP de segmentos capturados sem re-encodar")
    parser.add_argument("--serve",      action="store_true", help="Subir servidor local na porta 8765")
    parser.add_argument("--port",       type=int, default=8765, help="Porta do servidor (default: 8765)")
    parser.add_argument("--list",       action="store_true",   help="Listar mods instalados")
    parser.add_argument("--mods-dir",   metavar="DIR", default="./jdn_mods",
                        help="Pasta dos mods (default: ./jdn_mods)")
    parser.add_argument("--export",     action="store_true", help="Exportar mod para pasta pronta para upload (não sobe servidor)")
    parser.add_argument("--upload-neocities", metavar="SITE", help="Fazer upload do mod para o Neocities (ex: meusite)")

    args = parser.parse_args()
    
    global MODS_DIR
    MODS_DIR = Path(args.mods_dir)

    if args.list:
        cmd_list_mods()

    elif args.import_zip:
        if not args.hash:
            err("--hash é obrigatório com --import-zip")
            sys.exit(1)
        cmd_import_zip(Path(args.import_zip), args.hash)

    elif args.convert:
        if not args.hash:
            err("--hash é obrigatório com --convert  (use --serve + sniffer para descobrir)")
            sys.exit(1)
        ok_result = convert_video(
            source=Path(args.convert),
            dance_hash=args.hash,
            output_dir=MODS_DIR,
            profiles=args.profiles,
        )
        if not ok_result:
            sys.exit(1)

    elif args.export:
        if not args.hash:
            err("--hash é obrigatório com --export")
            sys.exit(1)
        export_mod(args.hash, MODS_DIR, Path("./jdn_mods_export"))

    elif args.upload_neocities:
        if not args.hash:
            err("--hash é obrigatório com --upload-neocities")
            sys.exit(1)
        upload_to_neocities(args.hash, MODS_DIR, args.upload_neocities)

    elif args.serve:
        run_server(args.port)

    else:
        parser.print_help()
        print(f"\n{Y}Dica rápida:{W}")
        print("  1. python3 jdn_dance_modder.py --serve          # iniciar servidor + sniffer")
        print("  2. Abrir http://localhost:8765/ no navegador")
        print("  3. Jogar JDN → ver o hash aparecer no sniffer")
        print("  4. python3 jdn_dance_modder.py --convert video.mp4 --hash SEU_HASH")
        print("  5. Jogar de novo — seu vídeo aparece! ✨")
        print("\n   Para usar com Neocities: python3 jdn_dance_modder.py --export --hash SEU_HASH")
        print("   e faça upload da pasta ./jdn_mods_export/SEU_HASH/ para seu site.")


if __name__ == "__main__":
    main()