"""Settings shared by every command. URLs (Cloudflare R2: cdn.worldwide-tv.dev) can be changed by environment
variables."""
import os

# the channel registry published by worldwide-tv-logos/database: channels.json (the mapping is here: mapping/)
REGISTRY_URL = os.environ.get('EPG_REGISTRY_URL', 'https://cdn.worldwide-tv.dev/database').rstrip('/')
# where the guides are published (used for the links written in index.json)
PUBLIC_URL = os.environ.get('EPG_PUBLIC_URL', 'https://cdn.worldwide-tv.dev/epg').rstrip('/')

PAST_DAYS = 7          # days kept before today (the sources do not give them back: they come from the archives)
FUTURE_DAYS = 7        # days published after today
SIZE_ALERT = 6 * 1024 ** 3       # the free plan of Cloudflare R2 holds 10 GB, database uses about 1.2 GB

# downloads (net.py)
USER_AGENT = 'worldwide-tv-epg (+https://github.com/worldwide-tv-logos/epg)'
PAUSE = 2.0            # seconds between two downloads of the same run
TIMEOUT = 300          # seconds
ATTEMPTS = 3           # a busy site (429, 5xx) or a cut response is tried again
RETRY_PAUSE = 30.0     # seconds before the second attempt, twice that before the third
MAX_DOWNLOAD = 500 * 1024 * 1024   # bytes; the largest feed (iptv-epg US) is about 60 MB
