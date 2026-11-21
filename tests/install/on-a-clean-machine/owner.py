"""Plays the owner on a one-time link: posts the form behind it, with the secret read from a file.

    python3 owner.py key <link> <file with the model key>
    python3 owner.py password <link> <file with the console password>

The secret is never an argument and never printed.
"""

import sys
import urllib.error
import urllib.parse
import urllib.request

kind, link, secret_file = sys.argv[1:4]
secret = open(secret_file).read().strip()
fields = {"key": {"key": secret}, "password": {"password": secret, "again": secret}}[kind]
request = urllib.request.Request(link, data=urllib.parse.urlencode(fields).encode(), method="POST")
try:
    with urllib.request.urlopen(request, timeout=60) as response:
        print(f"the link answered {response.status}")
except urllib.error.HTTPError as error:
    sys.exit(f"the link refused it with {error.code}")
