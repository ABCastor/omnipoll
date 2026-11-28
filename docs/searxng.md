# Running SearXNG locally

[SearXNG](https://docs.searxng.org/) is a metasearch engine: it forwards a query to engines such as Startpage, Mojeek and DuckDuckGo and merges their answers. omnipoll uses it as the `searxng` backend and as the only backend of `--private`, so a local instance is what keeps a private query on your machine (the engines SearXNG asks still see the query and your IP address, but no cookies or account, and nothing goes to Exa or Parallel).

omnipoll expects the JSON API at `http://127.0.0.1:8888`; set `OMNIPOLL_SEARXNG_URL` to use another address.

## Settings

Save this as `settings.yml`. `use_default_settings: true` keeps SearXNG's defaults and overrides only these keys:

```yaml
use_default_settings: true
server:
  bind_address: "127.0.0.1"   # loopback only
  port: 8888
  secret_key: "<generate one: openssl rand -hex 32>"
  limiter: false              # no rate limiter for a single local user
  public_instance: false
  image_proxy: false
search:
  formats: [html, json]       # omnipoll needs the JSON format enabled
engines:
  - name: brave
    disabled: true            # returns redirect links with an empty host
  - name: bing
    disabled: true            # often ignores query terms
  - name: startpage
    disabled: false
    inactive: false           # SearXNG ships it inactive: without this line it is not loaded at all
  - name: mojeek
    disabled: false
    inactive: false
```

Keep `secret_key` out of version control. To see which engines actually loaded, read `http://127.0.0.1:8888/config` (each engine has `enabled` and `categories`). The engine choices are a starting point: if an engine starts returning junk, disable it here and restart. DuckDuckGo often answers with a CAPTCHA; omnipoll then lists it under `engines_unresponsive` without marking the search degraded.

## Option A: Docker

```sh
docker run -d --name searxng -p 127.0.0.1:8888:8080 \
  -v "$PWD/settings.yml:/etc/searxng/settings.yml:ro" \
  docker.io/searxng/searxng:latest
```

The container listens on 8080 inside; the `-p` mapping publishes it on loopback port 8888 only. In the container, set `bind_address: "0.0.0.0"` and `port: 8080` in `settings.yml`.

## Option B: from source in a virtual environment

```sh
mkdir -p ~/.local/share/searxng && cd ~/.local/share/searxng
git clone https://github.com/searxng/searxng.git src
python3 -m venv venv
venv/bin/pip install -U pip setuptools wheel pyyaml
venv/bin/pip install -e src
# put settings.yml (above) in this folder, then:
SEARXNG_SETTINGS_PATH="$PWD/settings.yml" venv/bin/python -m searx.webapp
```

To keep it running on macOS, a LaunchAgent with `ProgramArguments` = `venv/bin/python -m searx.webapp`, `WorkingDirectory` = that folder, `EnvironmentVariables` → `SEARXNG_SETTINGS_PATH`, and `KeepAlive` = true is enough. On Linux, a systemd user service does the same.

## Check it

```sh
curl -s 'http://127.0.0.1:8888/search?q=test&format=json' | head -c 300
omnipoll 'test' --private
```

A `403` from the first command means the JSON format is not enabled. If `omnipoll --private` reports `searxng: failed ... unreachable`, the instance is not running at the configured address.
