# snstac package repository

Signed **apt** and **yum/dnf** repositories for [snstac](https://github.com/snstac) TAK gateway packages, served from GitHub Pages at **https://snstac.github.io/packages**.

No binaries live in this repo. The [publish workflow](.github/workflows/publish.yml) downloads the latest GitHub Release `.deb`/`.rpm` assets from each repo in [`products.txt`](products.txt), builds the repository trees with `reprepro` and `createrepo_c`, signs everything, and deploys the result as a Pages artifact. It runs on push, daily, and on manual dispatch.

## Using the repos

**Debian / Ubuntu / Raspberry Pi OS:**

```sh
sudo curl -fsSL -o /usr/share/keyrings/snstac.gpg https://snstac.github.io/packages/snstac.gpg
sudo curl -fsSL -o /etc/apt/sources.list.d/snstac.sources https://snstac.github.io/packages/snstac.sources
sudo apt update
sudo apt install lincot cockpit-lincot
```

**Red Hat / Fedora / CentOS Stream / Rocky / Alma:**

```sh
sudo curl -fsSL -o /etc/yum.repos.d/snstac.repo https://snstac.github.io/packages/snstac.repo
sudo dnf install lincot cockpit-lincot
```

## Adding a product

Add its `owner/repo` to `products.txt`. Its latest release must carry versioned `.deb` and/or `.rpm` assets (stable `*latest*` aliases and `.src.rpm` files are ignored). Use unique filenames across products: start with a letter or digit and use only ASCII letters, digits, dots, underscores, plus signs, tildes and hyphens. New releases are picked up by the daily run, or immediately via **Actions → publish → Run workflow**.

## Repository secret: `PACKAGES_READ_TOKEN`

The publish workflow downloads each product's latest release assets with
`gh api` by asset ID. Since most product repos are **private**, the default
`github.token` (scoped to this repo only) can no longer read their releases.
Set the repo secret **`PACKAGES_READ_TOKEN`** to a **fine-grained personal
access token** configured as follows:

| Field | Value |
|---|---|
| Token type | Fine-grained PAT (Settings → Personal access tokens → Tokens → Fine-grained tokens) |
| Repository access | **Only select repositories** — every `owner/repo` in [`products.txt`](products.txt), plus `snstac/aiscot` for the pinned iconset |
| Expiration | Per org policy (recommend 90 days; renew before expiry) |
| Permissions | **Contents: Read-only** on each selected repo (Metadata: Read-only is always granted) |

`Contents: Read-only` covers reading release metadata and downloading
release assets. The workflow injects it as `GH_TOKEN`; `build-repo.sh` fails
fast with a clear error if the secret is missing. When a repo is added to
`products.txt`, grant the token `Contents: read` on it (or reissue it) or the
daily build will 403 on that repo.

## Signing key

The snstac packaging key (RSA-4096, `oss@snstac.com`) signs apt `Release` and `InRelease`, yum `repomd.xml` and individual RPMs. Apt authenticates the debs through the signed indexes, not individual deb signatures. The publish job imports the `GPG_PRIVATE_KEY` Actions secret into a temporary keyring. Public key: [`snstac.asc`](https://snstac.github.io/packages/snstac.asc).

## Building locally

For a real build, set `GH_TOKEN` as described above and `KEYID` to the fingerprint of an available signing key. Use a dedicated checkout and keyring. The script stages a fresh build in the checkout and verifies it before replacing `site/`. It does not deploy.

```bash
sudo apt install gh reprepro createrepo-c rpm gnupg gpgv python3
./build-repo.sh
```

The default is a fresh release date and revision. To reproduce metadata, set `SOURCE_DATE_EPOCH` to a Unix timestamp valid for the signing key. This also fixes signing times. Use identical package bytes, RSA key, configuration and tool versions; the latest GitHub releases themselves are not pinned.

## Offline verification

Verify a static copy against a **separately trusted** binary export of the signing public key. Do not use the site's own key as the trust anchor. The verifier checks both published key formats, both apt signatures and their agreement, the SHA-256 chain through plain and gzipped Packages to every deb, and the signed yum metadata through primary XML to every RPM. RPM signature checks use a temporary database.

```bash
python3 verify_repo.py site /path/to/trusted-public-key.gpg
```

To test without a product token or signing key, install the build dependencies above plus `dpkg-dev`, `shellcheck`, `pytest` and `ruff`. The suite substitutes only the GitHub client, builds synthetic packages with `dpkg-deb` and `rpmbuild`, and generates a disposable RSA key outside the checkout. Missing tools fail the run rather than skipping tests.

```bash
shellcheck build-repo.sh tests/gh.sh
bash -n build-repo.sh
bash -n tests/gh.sh
ruff check .
pytest -q -ra
git diff --check
```
