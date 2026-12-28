---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-27
tags: [get-brolls]
---

# Security and privacy

## Report a vulnerability

Send it through the repository's [private reporting form](https://github.com/engenheirodevideo/get-brolls/security/advisories/new). Say which version you used (`getbrolls --version`), what happens and how to reproduce it. The supported version is the latest release: fixes go into it, not into older ones.

Do not open a public issue about a vulnerability, and leave secrets and client data out of the report. That form is the only private channel; there is no contact address.

**Português:** relate uma vulnerabilidade pelo [formulário de relato privado do repositório](https://github.com/engenheirodevideo/get-brolls/security/advisories/new), com a versão usada e os passos para reproduzir. As correções saem só na versão mais nova. Não abra uma issue pública.

## Check where a package came from

The workflow [`release.yml`](../.github/workflows/release.yml) builds and publishes the packages, from a tag on `main`. It uses trusted publishing, so no PyPI or npm token is stored in the repository. The jobs that run the tests or install tools can only read: they cannot change a release, sign or publish. PyPI records which workflow published each file, and npm has the same record since 2.6.6. The npm versions 2.6.4 and 2.6.5 were published by hand and have no record.

Replace `VERSION` with the number (these commands need `curl` and `jq`):

```sh
curl -s https://pypi.org/integrity/getbrolls/VERSION/getbrolls-VERSION-py3-none-any.whl/provenance | jq '.attestation_bundles[].publisher'
curl -s https://registry.npmjs.org/-/npm/v1/attestations/getbrolls@VERSION | jq -r '.attestations[] | select(.predicateType == "https://slsa.dev/provenance/v1") | .bundle.dsseEnvelope.payload | @base64d | fromjson | .predicate.buildDefinition.externalParameters.workflow'
```

Both answers must name this repository, `engenheirodevideo/get-brolls`, and `release.yml`. The second one also shows the tag. If a PyPI version, or an npm version from 2.6.6 on, has no record, or if the record names another repository, do not install that version, and [report it](#report-a-vulnerability).

## Trust and private data

Do not commit `.env`, originals, private manifests or clients' review exports. Review the tree before you publish. The Storyboard server listens on localhost only. The browser keeps data by address, port included, so no file of a project chooses that port: `serve` keeps the last one in `$GB_HOME/ports/`, by the path of the project. Do not distribute `.venv/`, `.tools/`, browser profiles, cookies or signed CDN pairs. The installers get the dependencies from the official registries.

Projects/JSON are trusted local data. Do not run the skill as a public service that accepts arbitrary URLs, paths or manifests. The internal HTTP transport for APIs/downloads resolves and checks every IP before the connection, connects to the checked IPs without a second resolution, keeps the HTTPS certificate/hostname check and blocks redirects. It does not use automatic proxies from the environment/system. This protection is not network isolation for external processes such as yt-dlp, FFmpeg or the browser.

The place of a collected clip and of a delivered file comes from the project manifest, which may arrive with the folder of another person. There, a clip is one file name inside a clip folder, and a delivery is one file inside a folder of `entrega/`: any other path (a parent folder, an absolute path, a drive, a folder turned into a link) is not read, written or renamed. `entrega/` goes to the client, so `deliver` takes only a clip that is a file itself, never a link to another place, and that has the recorded sha256. The clip folder as a whole may be a link to another disk. `export` follows no link at all.

The review does not authenticate who clicked: the import requires a human attribution with `--by`, which records who made the attribution and does not authenticate anyone. The importer checks the signature of the content and the version of the decision (`reviewEpoch`), so that old exports do not replace later decisions. Files without a decision version must be generated again by the Storyboard; do not edit the JSON to get around a refusal.

The text of a source (title, creator, license, reason) is data that somebody else wrote. The Storyboard, the contact sheet, the documents of the delivery and the output of the commands never show in it a character that nobody sees or that turns the direction of the text around, such as U+202E, which can make a title read as another one. The project keeps the text as the source gave it.

What the person writes on the page can reach a command that `status` suggests: the link of another video goes into `resolve --url`. It goes as an address only, with every character that a terminal can read in its `%` form, inside quotes. The comment never goes into a command.

A project that somebody else made also gives words to the suggested commands: the searches and the lines of BRIEF.md, the ids and the times of the manifest, the name of the folder. On macOS and Linux they go between single quotes, where a shell reads nothing. On Windows no quotes are safe in PowerShell, cmd and Git Bash at the same time, so what one of them could read never goes into the command. A time in the manifest that is not a number is refused.

File permissions: on macOS and Linux, getbrolls writes private files with mode 0600 and private folders with 0700. On Windows this POSIX mode has no equivalent: getbrolls applies the equivalent ACL when it creates each private file and folder, with the limits described in [Private files and folders](#private-files-and-folders).

## Where the data goes

| Stage | Destinations | What travels |
|---|---|---|
| Installation | PyPI (pip in `requirements-bootstrap.txt` and the set in `requirements.txt`, pinned by version and sha256, installed with `--require-hashes --only-binary :all:`), npm registry (`assets/playwright/package-lock.json`), optional Chrome/browser in a separate step | Only the download of the dependencies. `npm ci --ignore-scripts` does not download a browser or run package scripts. |
| Execution | CDNs of YouTube, TikTok and Instagram through yt-dlp/curl; APIs of Pexels, Pixabay, Wikimedia Commons and NASA; the host of a direct `.m3u8`/`.mp4` link through yt-dlp; the page of an unknown host passed to `resolve --url` (one HTML read, with no cookie) and, if it has an embedded player, the public HTTPS host of the player script (one script at most) and the host of the video that the script cites (through yt-dlp, with the page as referer); there is no list of hosts by name | The requested URL, search terms and, when there is one, the key of the chosen stock library, which goes only to its own provider, over HTTPS (the Pixabay key goes in the query string, because of that provider's API; it is redacted from the logs and from the error text, and the name of the cache file is a sha256 of the whole URL, key included, in a private folder). The signed CDN URL goes only to that CDN, through curl. |
| Never leaves | Projects, imported originals, review JSON, the whole `.env`, cookies, authentication headers and browser profiles | They stay on the local disk; the skill sends none of this information to third parties. Keys and signed CDN pairs go only to the provider or CDN they belong to, as above, and do not appear in reports or in the Storyboard. |

No telemetry: the skill does not send data to any service of its own. There is no author endpoint, usage collection or automatic error report; all traffic goes to the source you chose or to the official dependency registries.

## Direct link and page with an embedded player (known residual risk)

`resolve` checks the host of a `.m3u8`/`.mp4` link: public HTTPS only, no credential, port 443, no ambiguous numeric host such as `0177.0.0.1`; an invalid port is refused with a message. It also resolves the name to refuse a private or local address, including the IPv6 prefixes that embed or translate any IPv4, even a public one: NAT64 (`64:ff9b::/96`, `64:ff9b:1::/48`), IPv4-compatible (`::a.b.c.d`), IPv4-mapped (`::ffff:a.b.c.d`), SIIT (`::ffff:0:a.b.c.d`), 6to4 (`2002::/16`) and Teredo (`2001::/32`), plus the IPv4 anycast relay of 6to4 (`192.88.99.0/24`). The same single rule covers all outgoing traffic: the internal transport, the checked egress proxy and the IP pin of the curl in the Instagram collector. Before each run of yt-dlp (preview, `inspect`, `fetch`), and already during the `resolve` of a page with an embedded player, getbrolls reads the HLS playlist and one level of variants through the internal transport, with the IP checked and every redirect checked again. It refuses the video if any address cited (variant, rendition, segment, `EXT-X-KEY`, `EXT-X-MAP`) is not public HTTPS on 443, if the playlist cites more than 8 hosts or 16 variants, or if the key belongs to browser DRM. The playlist is read the way yt-dlp's native downloader reads it (`parse_m3u8_attributes`, the reference reader; FFmpeg reads nothing remote): by its bytes, in UTF-8, without the `charset` that the response declares, and with a line ending only at `\r\n`, `\r` or `\n` (the downloader splits with `splitlines()`; its other line breaks are refused, so both reads give the same lines). Any of these makes getbrolls refuse the playlist, because yt-dlp and the check would read the same text in different ways: a C0/C1 control character; a Unicode line or paragraph separator; a byte that is not UTF-8 (the downloader drops it silently, and `#\xffEXT-X-KEY:…` would become a key for it); an address outside visible ASCII; a repeated `URI` (or another `…-URI`) in one tag; an unclosed quote; text after the closing quote without a comma; `URI=` inside a quoted value, or a backslash inside quotes (which another HLS reader would read as an escape); an attribute name outside `[A-Z0-9-]` (such as `X_URI` and `_URI`, which yt-dlp reads as `URI`); `#EXT-X-KEY`/`#EXT-X-MAP` without the `:` right after the name (the native downloader finds these tags by their prefix, without requiring the `:`, and reads the attributes from `line[11:]`: `#EXT-X-KEYXURI=…` would be a key for it); `URI=` in the raw text of the line that does not match a `URI` attribute that was found (in an `#EXTINF` or in a tag without `:`); and addresses different from the ones yt-dlp would find (compared with the dictionary from the literal regex of `parse_m3u8_attributes`, from yt-dlp 2026.08.19, where the last repeated name wins). For an `.mp4`, only the start is read (the first 512 bytes, with `Range`), and it goes on only when it starts as MP4: HTML, XML or HLS behind an `.mp4` name is refused, because yt-dlp would read those too. yt-dlp receives the final URL, after the checked redirects. The page and the `player.js` have a size limit and a total time limit of 30 s per read, redirects included, from the headers to the end of the body: when the time runs out, a timer drops the connection, so a server that sends one byte at a time does not hold up `resolve`. A hostile `charset` in the `Content-Type` (`idna`) falls back to UTF-8. A name with an empty label or one of more than 63 characters (`a..b.example`), an unclosed bracket (`https://[::1/`) and a multicast address or one in the SRv6 block `5f00::/16` are refused as an invalid or non-public destination, with no DNS query in the case of the name.

**Checked egress proxy.** yt-dlp fetches again, on its own, what was already checked: it follows redirects, requests segments, keys and variants, and resolves the DNS once more. That is why, on the open route (`direct_stream` and `embedded_player`), getbrolls starts an HTTP CONNECT proxy while the command runs, on `127.0.0.1` only, on an ephemeral port, and passes it to yt-dlp (`--proxy`, and `http_proxy`/`https_proxy` in the environment, without `no_proxy`). Each connection becomes a `CONNECT host:443`: the proxy resolves the name, requires every address to be public (the same rule as above) and connects to the checked IP, without a second query. A redirect or segment that points to `127.0.0.1`, `::1`, `169.254.169.254`, a private network, NAT64 or an IPv6 that embeds an IPv4, a port other than 443 and plain-text `http://` are refused at connection time, without a single byte sent to the destination. TLS stays end to end between yt-dlp and the server, and yt-dlp checks the certificate. The proxy log records only the host (`event=egress`, `result`, `reason`). The proxy sees only HTTP and `CONNECT`. The `rtmp`, `rtmps` and `ftp` protocols ignore it, and FFmpeg's HLS accepts a segment and a key at `httpproxy://HOST:PORT/…`, which opens direct TCP to `HOST:PORT` (the server can give FFmpeg a playlist different from the one that was checked). That is why, on the open route, FFmpeg never reads anything remote. The yt-dlp format selector accepts only a single-file HTTPS or HLS format (`[protocol~='\A(https|m3u8_native|m3u8)\Z']` in each alternative, anchored at both ends with `\A` and `\Z`, because `$` would match before a final line break, and without joining tracks: never plain-text `http` and never a DASH segment). yt-dlp runs without FFmpeg (`--ffmpeg-location` in an empty folder, so neither its FFmpeg downloader nor its FFmpeg fixups exist) and downloads the whole video with the native downloader, where each fragment and the AES-128 key go through the proxy and an unknown scheme (`httpproxy`, `tcp`, `rtmp`, `ftp`) fails without a connection. After that, the cut of the range is local: FFmpeg receives only the downloaded file, with `-protocol_whitelist file` and a `-format_whitelist` of video formats (MP4/MOV, MPEG-TS, Matroska/WebM), so a playlist disguised as a video opens nothing. The price: the whole video is downloaded before the cut (the largest size up to 1080 on the short side, or the smallest above it when the source has only larger ones; time limit of 15 min), and a source that offers video and audio only in separate tracks comes out without audio. The header of the request to the proxy has a total time limit of 10 s (not per read), and an unexpected error in a tunnel becomes one log line, with no traceback. A local process that found the port would reach only what it can already reach on its own: public HTTPS on 443. YouTube, TikTok and Instagram do not go through the proxy.

**DRM.** The `drm` key of the embedded player does not refuse anything: the video is tried the way the browser plays it, including with AES-128 and the key that the server delivers (yt-dlp does this). Only browser DRM declared in the playlist (`KEYFORMAT` Widevine `urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed`, FairPlay `com.apple.streamingkeydelivery` or a `skd://` key, PlayReady `com.microsoft.playready`) stops the route, with a `suggested_route` to another source of the same video. getbrolls never extracts or derives a key from a CDM.

What remains: a server that answers differently on the second read can still swap the video or the playlist for another one, but only through public addresses on 443, because every connection of the download goes through the proxy (HTTP/HLS only, through yt-dlp's native downloader) and FFmpeg reads only the local file. The "alternative video" of the embedded player's anti-download protection produces a warning (`EMBEDDED_PLAYER_DECOY_POSSIBLE`) only when the player's configuration has a generic key for it (several renditions in the script do not count). The names of those keys do not come from a verified player, a player that uses another name does not raise the warning, and a swap made only on the server, with no mark in the script, cannot be detected without the network. A player script found only by its file name, with no player element or folder, may carry an example link from a library; it produces a warning (`EMBEDDED_PLAYER_GUESSED`). Compare the preview with the video on the page before you approve.

## `.env` and paths that become execution

The `.env` that counts is, in this order: `--env-file`, `GB_ENV_FILE` (only in the process environment, never inside a `.env`), the `.env` in the installation folder (checkout) and, last, `$GB_HOME/.env`. Only one is read; they are never mixed. Whoever writes to any of them chooses executables and runtime folders: `GB_VENV_PATH` and the `GB_*_PATH` variables point to yt-dlp/ffmpeg/ffprobe, and `GB_RUNTIME_DIR` points to the folder with `.venv/` and `.tools/` that yt-dlp and Playwright come from. `GB_RUNTIME_DIR` can come from `GB_ENV_FILE` or from the checkout's `.env`, the same vector as `GB_VENV_PATH`: treat those files (and the installation folder) with the same trust as the executables themselves. Without `GB_RUNTIME_DIR`, the runtime (of the package, the checkout and the plugin; the installers only call `setup`) lives in `$GB_HOME/runtime/<dependency version>/`: that folder has the same trust as one of your own executables.

`setup` runs `pip install --require-hashes --only-binary :all:` and `npm ci --ignore-scripts` with fixed arguments, never through a shell. `requirements.txt` pins each Python dependency, transitive ones included, by its version and by the sha256 of the files that PyPI publishes. `setup` installs only wheels, with no build step: pip refuses a wheel whose hash is not in the list, and the `--only-binary` option (which wins over `PIP_NO_BINARY` and `pip.conf`) blocks the sdist, whose build tools pip does not check by hash. On Linux, macOS and Windows with Python 3.11 to 3.14 there is a wheel for every package; on a platform without a wheel (Python 3.15, Windows ARM64, 32-bit Linux) `setup` fails early, with the usual pip message, instead of building. A new venv starts with the pip of Python's `ensurepip` (and its setuptools, on Python 3.11), and the trust in those two is the trust in the Python installer. That first pip only installs the pip pinned in `requirements-bootstrap.txt`, checked by sha256, which then installs the rest; `setup` does not use that setuptools. `setup --upgrade ytdlp` is the explicit way out: it asks the index for the newest version, with no hash and no `--only-binary`. Use it only when you want to leave the reviewed set. `npm` has the equivalent lock in `package-lock.json` with `npm ci`. The hashes prove that the file is the one PyPI published when the set was reviewed, not that the package is harmless. The environment of these child processes does not carry variables that end in `_API_KEY`, `_TOKEN` or `_SECRET`, nor `PYTHONPATH`/`PYTHONHOME`; the only exception is `NPM_TOKEN`, given only to `npm ci` (the `.npmrc` of a private registry reads it). A `runtime/<version>` folder that is a symbolic link or a junction is refused: `setup` does not install into the target of the link.

## Secrets in this repository

The repository, its workflows and its environments hold no token: PyPI and npm accept the publication through the identity of the release workflow. CI looks for secrets in every commit with gitleaks before a merge, and GitHub refuses a push that has a known kind of key. The keys in `tests/` are made up: they check that the program hides a real one.

## Private files and folders

On macOS and Linux, what this documentation calls private is created as 0600 (file) or 0700 (folder): `diagnostics.jsonl`, `roteiro-reviews.jsonl`, `queue.json`, the library index, `trusted-profiles.json`, `.serve.pid`, `.serve.log` and the rotated log, the decisions saved by the Storyboard, the `.getbrolls-sources/` cache with the media inside it and the work folder of each plugin route, the cache of provider responses, `plugin-data/<id>/`, the runtime folder `$GB_HOME/runtime/<version>/`, and `$GB_HOME/logs/` with `getbrolls.log` and the salt that scrambles names in the logs. On Windows these bits do not exist, so getbrolls applies the equivalent ACL **at creation**, with the `icacls.exe` in the system folder (`%SystemRoot%\System32`; never an `icacls` found in the current folder or in the `PATH`). The first step is `icacls <path> /grant:r *S-1-3-4:(F) *S-1-5-18:(F) *S-1-5-32-544:(F) /inheritance:r /L` (for a folder, `(OI)(CI)(F)` on each one, so that what is created inside it inherits the same), through a list of arguments, with no shell. Right after it comes `icacls <folder> /restore <file> /L`, which writes the whole DACL at once from an SDDL text with only these three SIDs (`/grant:r` replaces only their entries and leaves any other explicit entry, such as the one of the account that created the file; `/restore` removes it, and runs only after the grant succeeds). The text that `/restore` reads is created only after the grant succeeds, in the temporary folder of the Windows user profile (`%LOCALAPPDATA%\Temp`; never the one in `TEMP`, which may point to a folder where other accounts can write), and is deleted right after; without that folder, `/restore` does not run and the log line has `outcome=error`. Access stays with the owner (OWNER RIGHTS: whoever owns the file, usually the account that created it), SYSTEM and Administrators, the same set that Python itself gives on Windows to a folder created with `os.mkdir(path, 0o700)` in the versions with the fix for CVE-2024-4030; nothing is inherited from the folder above, and the other users of the machine lose access. The accounts go by well-known SID, never by name: nothing depends on `USERNAME` or `USERDOMAIN`, and another account with the same name never takes the place of yours. In an elevated administrator session, with the Windows policy that makes the Administrators group the owner of what its members create, the owner becomes Administrators, and the same account, running later without elevation, can no longer read the file (the same goes for Python's `os.mkdir(path, 0o700)`). The grant comes before `/inheritance:r`, so that a refused grant does not take the inheritance away with it (the Windows CI confirms that this holds for the real `icacls`), and `/L` makes `icacls` act on a link, never on its target (a link found in place of the file is refused before that).

The content is written only after the ACL: the file is created empty, receives the ACL and only then is written. The temporary files of `queue.json`, of `trusted-profiles.json` and of the source index, the response cache, the VTT, the saved decisions, the private copies and the salt are also created exclusively, with `O_EXCL`; `.serve.pid`, `.serve.log` and the rotated log, `diagnostics.jsonl`, `roteiro-reviews.jsonl`, the installation log and the temporary file of the library are created empty, not exclusively. Downloaded media is the exception, because yt-dlp or the plugin writes it, inside the private work folder; it receives the ACL before it gets its final name in the cache. Between the creation and the ACL there is still an instant when the (empty) file has the ACL that the folder gives, and whoever already has access to the folder can open it in that instant and keep the access. Only creating the file already with the Win32 security attributes closes that instant, and that is left for 2.7. Inside the private folders the instant does not exist: what is created in them already inherits their ACL.

If the ACL cannot be applied (no `icacls.exe` in the system folder, a link in place of the file, a timeout, a disk without ACLs such as exFAT), the command goes on and the file keeps the ACL that the folder already gave. The reason goes as an `event=op` line (`operation=proc.run target=icacls outcome=error`) to `getbrolls.log`, the same single line that records the two steps when they succeed (`outcome=ok`). If the grant passed and `/restore` failed, the file keeps the grant and has no inheritance, but it also keeps the other explicit entries it already had. The installation log and the salt of the logs are the exception: they are created while a line is being written, and a line about them would trigger itself again, so the failure there is silent. The ACL is applied only when the file or folder is created: what an earlier version left on disk is not adjusted, and a folder that already existed (a `GB_HOME` you chose, for example) is never restricted. This does not protect against someone who already runs as your user, nor against an administrator of the machine, who still has access; the gain is that the other users can no longer read it.

### External tools on Windows (known residual risk)

Only `icacls` is looked up by the absolute path of the system folder. The other external tools run by their plain name (`curl`, `ffmpeg` and `ffprobe`, when no `GB_FFMPEG_PATH`/`GB_FFPROBE_PATH` points to an executable) or are found with `shutil.which` (`git`, `npm`, `node`, `yt-dlp`, `deno`). On Windows, `CreateProcess` with a plain name and `shutil.which` look at the **current folder before** the `PATH`: a `curl.exe`, `ffmpeg.exe` or `git.exe` placed in the folder where you run the command wins over the system one. On macOS and Linux the current folder is not part of the search.

This is documented as a residual risk, not as a protection: projects are trusted local data (see [Trust and private data](#trust-and-private-data)), and exploiting it requires that someone has already written an executable to the folder where you run the command. Until 2.7, which will resolve each tool once to an absolute path without the current folder, run getbrolls from a folder that only you control (not from a downloaded or shared folder), or point `GB_FFMPEG_PATH`, `GB_FFPROBE_PATH` and `GB_YTDLP_PATH` to the executable you installed. The other tools have no path variable: check that there is no `curl.exe`, `git.exe` or `npm.cmd` in the current folder.

## `getbrolls.toml` profile

The profile is configuration that becomes execution: `tools.ffmpeg`, `tools.ffprobe`, `tools.ytdlp` and `tools.venv` become the executables (and the venv) that the CLI runs, and `runtime_dir` points to the folder that yt-dlp and Playwright come from. That is why it counts only when it is trusted:

- **Who trusts it.** `GB_PROFILE` in the process environment (the same boundary as `GB_VENV_PATH`), the exact `$GB_HOME/getbrolls.toml`, or a `profile --action trust --yes --expect <sha256>`, which writes the sha of the bytes to `trusted-profiles.json`. If one byte changes, it stops counting until it is trusted again.
- **Where the trust is stored.** `trusted-profiles.json` is in the `GB_HOME` from before the profile, never in the `home` that the profile itself chooses: otherwise it would trust itself.
- **Child processes.** The CLI passes the profile it already checked to the child processes in `GB_PROFILE` + `GB_PROFILE_SHA256`; the child trusts it because it came from the environment, but refuses if the sha no longer matches the file (edited in the meantime). Without a valid profile, the child receives `GB_PROFILE=off`, never a new search.
- **Refusals.** `getbrolls.toml` must never be a symbolic link. It must be a regular file and, on POSIX, it must belong to the current user and must not be writable by the group or by others.
- **A relative `home`.** A relative `home` (or `runtime_dir`, `cache_dir`) can fall inside the repository where the toml lives. The sha of the profile covers only the toml: someone who can write to the repository could later leave a `.env` (which chooses executables) or a `plugins.json` (which enables plugins) in that folder, or a `marketplaces.json` (which says where they come from). Mitigation: the preview of `profile --action trust` warns in `warnings` when one of these folders is inside the folder of the toml (and when `plugins` cites an id that is not installed), and, when `GB_HOME` comes from the profile, the `.env`, the `plugins.json`, the `marketplaces.json` and the `marketplaces/` folder in there go through the same refusals as the toml (a link, another owner, writable by the group or by others). Prefer folders outside the repository.
- **Without trust**, only the commands that diagnose (`doctor`, `profile`, `capabilities`, `setup --check`/`--where`) run, and they report the problem; everything else stops with code `2` before it touches anything.

## Outside files (single reader)

In 2.6.0 no command uses this reader yet: it exists for commands of a later version, the ones that read what comes back from a bridge (`handoffs/`) and the ones with `--project-dir`. What `resolve --file`, `import-review --file` and the other commands of this version read, chosen by you on the command line, does not go through it, and no command emits `UNSAFE_INPUT` today. The rules below describe the reader, for when those commands arrive.

What getbrolls reads from a folder that another person or another program wrote (what comes back from a bridge in `handoffs/<bridge>/NNN/`, a file that a command copies into the project, the `--project-dir` folder) goes through one single reader, `scripts/getbrolls/reader.py`. It goes down from the root that the core chose, one name at a time, and refuses a link or a junction in any part of the path. It opens only a regular file, without following a link. On macOS and Linux it goes folder by folder through the descriptor. On Windows it checks each part and the identity of the opened file and, when listing, the identity of each subfolder when it opens it and again after listing it. On Windows a race window still remains between the checks, for example a junction put in place of a folder after the descent and undone before the second check; on POSIX the listing reopens each folder through the descriptor from the root and does not need that second check. It refuses text with more than one name on disk (hardlink), a file over the limit (256 KiB for text, 64 KiB for JSON, 5 MB for a component) without reading past it, text that is not UTF-8 or that has a NUL, and JSON with a repeated key, NaN or deep nesting. A folder without read permission is an I/O error (`IO_ERROR`), never "does not exist". The refusal comes out with `reason_code` `UNSAFE_INPUT`.

The copy into the project comes from the same open descriptor, with the sha256 computed in the same pass: the file written is exactly what was read, and it never overwrites another file. Outside text that reaches an output (for example, text that comes back from a bridge) becomes `untrusted_text`: a paragraph of up to 4 KiB, with no control or direction (bidi) character, with no secret, URL or absolute path, always with the origin. It is data, never an instruction. The "no secret" part has limits: the redactor covers one-word secrets, so a secret of several words cut by the input window (four times the limit) can leave a piece behind; an invisible character that is not a formatting one (grapheme joiner, variation selector, hangul filler, private use) still splits a token in two; and an invisible character right next to a quote of a quoted key keeps the value from being recognized. Zero-width, bidi, BOM and soft hyphen between two ASCII letters, digits, `_` or `-` are deleted (the token comes back whole), except before a path, a URL or a drive letter and around a secret keyword or `Bearer`/`Basic`, where they become a space.

## Plugins

SDK plugins (`docs/SDK.md`) are opt-in by id: nothing in `$GB_HOME/plugins/`
runs without an explicit opt-in (`plugins --action install … --yes --expect <sha256>` or `plugins --action enable --id <id> --yes`), and enabling
writes a hash pin over the whole folder: any change in the content
suspends the plugin until it is reviewed again. The hash frames each file (the length of the
path, the path and the sha256 of the file, under a domain label), so two
different folders do not have the same pin. The permissions declared in the manifest
(`permissions.network` and `permissions.env`) are checked in the channels of the SDK
itself (`api.get_json`, `api.env`), not in a process isolation layer.
The ids of the official plugins (`hyperframes`, `davinci`, `asr`, `analysis_vision`, `analysis_audio`, `analysis_ocr` and `analysis_game`) and the prefix `<official>_` are refused in any plugins folder and in any marketplace index: a third-party plugin cannot pass itself off as official. The official bridge (today `hyperframes`) ships in the package, in `plugins/bridges/`, and loads only if the hash of the folder is the one the core pinned in `official_pins.py`. It does not go through `plugins.json`, and no `plugins` action turns it on, turns it off or removes it (only `GB_PLUGINS` and the profile turn it off). The guarantee is the pin (the hash of the folder that shipped in the package, generated inside the core) plus the origin of the wheel: only the official code that the package carries is accepted, and a user's copy with an official id is `invalid` and never runs. This pin protects against an accidental edit or copy, an extra file, a link, bytecode other than what the installer compiles and a folder with the same id in `$GB_HOME/plugins`. It does not protect against someone who can write to the folder of the installed package: that person can already edit the core itself. There is no sandbox: the official code runs with the permissions of whoever runs the CLI. The test `tests/test_official_plugins_purity.py` is a review aid that runs in the suite and refuses the known families of escape (imports, names that open a file or run code, frame attributes, private members or members outside the list of the `api` object); it is not a sandbox or a guarantee. The `.env` gives a plugin only variables in its own namespace (`<ID>_...`),
never one of the core or of another plugin, and that variable is never exported: only
the `api.env` of the owning plugin reads it, and subprocesses (git, ffmpeg, yt-dlp, playwright),
OpenSSL and Python's `ssl` do not see it. A name that system tools
read (`GIT_*`, `XDG_*`, `OPENSSL_*`, proxies...) only produces a warning, because the value
does not reach the environment.
**The SDK is not a sandbox**: an enabled plugin runs with the same
permissions as whoever runs the CLI, and it has no egress of its own beyond what its
code does. Only enable plugins whose code you have read and that you trust.

Plugin routes bring the file, but the core decides the rest: the route writes only to the
work folder that the core creates in `.getbrolls-sources/` (and deletes at the end, or in
the next `preview`, `inspect`, `fetch` or `deliver` if the run was killed), and the
file it returns is refused if it is outside that folder, is a symbolic link, is empty, is
larger than 512 MB or cannot be read by `ffprobe`. A route that consumes a license or quota
(`stage="fetch"`) never runs in `inspect`, `preview` or a sweep: only in
`fetch`, after the human approval and the `permit`. `api.download` follows the
transport of the core (HTTPS, public IP, no redirect, host in
`permissions.network`) and accepts an authorization header and a signed URL without
recording them in the log or in an error message. `api.local_file` reads only files
inside `permissions.paths` (specific folders: never `/`, the root of a
drive, `~` or the whole home folder), without following a link and always as a copy. On
macOS and Linux, the `permissions.paths` folder is opened by going down from `/` along the
path stored in the pin at `enable` (shown in the preview), without following a link; a
folder that no longer matches the stored one is ignored, with a warning. On Windows
the old check applies, which still leaves a race window, and a junction
does not require an administrator. `api.local_file` accepts a hardlink and records it in the log;
the resolvers refuse it. `permissions.paths` and `permissions.network` appear
in the preview of `enable` and of `install`. The response of a plugin's `api.get_json`
never goes to the cache on disk. Plugin commands (`getbrolls x`) only read the project,
through copies; the only write is in `analysis/`, with the permission `project_write: ["analysis"]`. `install`/`update` pin every git repository by commit (the full
40-character sha, fetched on its own with `fetch --depth 1`), never do a
`checkout` and write each file from the raw blob, with no filter, hook or
`autocrlf`. Git runs with `GIT_TERMINAL_PROMPT=0`, without the inherited `GIT_*`
variables except the ones that you use to reach the server (`GIT_SSL_CAINFO` and `GIT_SSL_CAPATH`, and for an SSH
address `GIT_SSH_COMMAND`, or `GIT_SSH` with `GIT_SSH_VARIANT`), only with the `https` and `ssh` transports (and `file` only when the origin
is a local folder that the person gave; `ext::` is refused), with
`transfer.fsckObjects=true`, with no `init` template and no hooks. `--commit`,
`--ref` and `--subdir` are validated before any git runs (nothing that starts
with `-`, no `..`, no VCS folder). These are refused: a URL with a credential, query
or fragment; a symbolic link and a submodule; a version control folder outside the
top level; a Git LFS pointer (LFS never runs); and a file name that is not in NFC. No
plugin code runs during install. Limits of the pin's sha256: the mode bits
(executable or not) do not count, and operating system junk files (`.DS_Store`,
`Thumbs.db`, `desktop.ini`) committed to the repository are never written and
stay out of the hash, so the plugin code must not read those names. `plugins --action remove`
deletes the plugin folder and its state in `plugins.json`; when `plugins/<id>`
is a link, only the link goes away, and the target is not touched. `GB_PLUGINS=off` turns everything off; `GB_PLUGINS=id1,id2`
only chooses among the plugins already enabled with a valid pin: it never loads a
plugin that is not enabled, or one whose content changed since the `enable`.

Plugin marketplaces are indexes pinned by commit: the index is read only at the
recorded commit, and the cache in `$GB_HOME/marketplaces/` is checked by sha256 at
every read. Installing through the marketplace (`install --id <id>@<marketplace>`)
does not trust the index for anything beyond saying where the plugin comes from and what it
has to be: the content is materialized as in a `--source` and refused if the
sha256 is not the `content_sha256` of the entry, or if the manifest differs from the entry
(permissions, contributions, compatibility, license). A withdrawn entry
(`yanked`) is refused, and the workspace profile can limit the marketplaces it
accepts. The `tier` of the entry is what the index **declares**: any marketplace
can write `official`. The 2.6 line has no remote official index: no
marketplace comes out with `tier_verified: true` (only an entry of an official index, with the
`requires_getbrolls` range inside the line, would), the output says "declared
by the marketplace, not verified", and `marketplace-add` warns. What this version
guarantees is the plugins in the package, pinned by hash. The tier never waives a check. For a plugin without
permissions, the index fills in `--expect` in advance: an agent that copies that value
skips the human reading. Installing a plugin that asks for any permission, or an
`update` that adds a permission, requires another `--expect`: a value derived from the
sha256 of the content and from the permissions, which the index does not carry. It is not a secret
(an agent can compute it): it gets in the way of whoever copies the sha from the index, but it
does not guarantee a human reading. Two things lead the agent to show the preview to the person: the
preview in a separate call (`install` without `--yes` always stops at it) and the skill.
`update --all` only lists; nothing is updated in a batch. `marketplace-update` accepts
an index commit that does not descend from the pinned one (it goes back, or the history was
rewritten) only with `--allow-rollback`. A pinned commit with a `ref` that is not the tip
of that ref becomes a warning in the preview: in GitHub's fork network, a commit of a fork
is also served by its sha in the original repository, so the sha alone does not prove
which repository the code came from. Whoever maintains the marketplace chooses what
goes into the index; they do not review or sign the code. Keep reading the code
of every plugin you enable.

An exception raised by plugin code appears only by its type: its text
(which may carry a token) does not reach the message, `diagnostics.jsonl` or
the log. Only `PluginError`, sanitized and with the values of `permissions.env`
replaced by `[REDACTED]`, shows text. The plugin does not write evidence
of rights either: `ORIGEM.md` and `credits.md` carry only what the human recorded with
`permit` and the license that the core noted from the `fetch` route, each field on one
line. A plugin call has no time limit: a plugin that hangs holds the
command until Ctrl+C.
