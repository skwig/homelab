# 🏠 homelab

## Production env

Currently running on a single instance running Talos.
Reconciles `kubernetes/clusters/production`.

```sh
Host: ThinkCentre M910q
CPU: Intel(R) Core(TM) i5-6500T (4) @ 3.10 GHz
GPU: Intel HD Graphics 530 @ 1.10 GHz [Integrated]
Memory: 15.51 GiB
Disk: 1000 GiB
```

### Getting started

1. Apply [OpenTofu](https://opentofu.org/) from [iac](./iac/)
2. Install [Talos Linux](https://www.talos.dev/) from [talos](./talos/)
3. Create a secret to access Azure based on OpenTofu output
   ```sh
   kubectl create namespace "external-secrets"
   kubectl create secret generic azure-credentials --from-literal=ClientID="$(tofu output -raw client_id)" --from-literal=ClientSecret="$(tofu output -raw client_secret)" -n "external-secrets"
   ```
4. Generate a finegrained PAT exclusive to this repo with permissions listed [here](https://fluxcd.io/flux/installation/bootstrap/github/#github-organization)
5. Install [Flux](https://fluxcd.io/)
   ```sh
   flux install
   flux bootstrap github --owner skwig --repository homelab --branch master --path ./kubernetes/clusters/production --personal
   ```

## Dev env

Disposable cluster with [Talos](https://www.talos.dev/) on Docker, Flux, and a local OCI registry.
Reconciles `kubernetes/clusters/dev` from a snapshot of the current working tree, including uncommitted and untracked non-ignored files.

Dev uses the same cluster base as production and applies its patches in the [dev overlay](kubernetes/clusters/dev/kustomization.yaml), leaving production behavior unchanged.

See `just dev` for commands.

The state directory is `$XDG_CACHE_HOME/homelab-dev`.

## Storage classes

- `local-path-*` - Used when storage cannot be over the network (e.g. postgres)
- `nfs-share-*` - Used when storage is on NAS, but can be accessed WITHOUT authentication
- `smb-share-*` - Used when storage is on NAS, but should be accessed WITH authentication
- `null` - Used when statically provisioning `PersistentVolume` with a specific driver

## Cluster secrets

**Key Vault:** `skwig-homelab-kv-euw-prd`. Inventory follows the production manifests.

| Key Vault name | Source | Notes |
| --- | --- | --- |
| `discord-homelab-channel-webhook` | Discord channel integrations | **Format:** full webhook URL |
| `discord-osrsprices-channel-webhook` | Discord channel integrations | **Format:** full webhook URL |
| `discord-windmill-channel-webhook` | Discord channel integrations | **Format:** full webhook URL |
| `gickup-github-token` | GitHub | **Access:** read all repositories in backup scope |
| `home-assistant-db-backup-accesskey` | Versity S3 credentials | **Bucket:** `home-assistant-db-backup`<br>**Access:** read, write, list, delete |
| `home-assistant-db-backup-secretkey` | Versity S3 credentials | **Pair:** `home-assistant-db-backup-accesskey` |
| `homelab-flux-github-classic-token-packages` | GitHub classic personal access token | **Scope:** `read:packages`<br>**Access:** OSRS Prices, Todo, and WoWF Prices GHCR packages |
| `homelab-flux-github-token` | GitHub | **Access:** read `skwig/OsrsPrices`, `skwig/CustomTodo`, and `skwig/WowfPrices` (`gh-pages`) |
| `homelab-flux-github-username` | GitHub account | **Account:** owner of `homelab-flux-github-token` |
| `homelab-wowf-prices-blizzard-basic` | Blizzard API credentials | |
| `immich-db-backup-accesskey` | Versity S3 credentials | **Bucket:** `immich-db-backup`<br>**Access:** read, write, list, delete |
| `immich-db-backup-secretkey` | Versity S3 credentials | **Pair:** `immich-db-backup-accesskey` |
| `immich-smb-share-password` | | **Pair:** `immich-smb-share-username` |
| `immich-smb-share-username` | | **Access:** read-only on `Immich_Bind` |
| `jellyfin-root-password` | Jellyfin `root` account | |
| `linkding-db-backup-accesskey` | Versity S3 credentials | **Bucket:** `linkding-db-backup`<br>**Access:** read, write, list, delete |
| `linkding-db-backup-secretkey` | Versity S3 credentials | **Pair:** `linkding-db-backup-accesskey` |
| `linkding-superuser-password` | Generated password | |
| `linkding-superuser-username` | | |
| `mailjet-apikey` | Mailjet API credentials | |
| `mailjet-secretkey` | Mailjet API credentials | **Pair:** `mailjet-apikey` |
| `n8n-bank1readonly-apikey` | | **Access:** read-only |
| `n8n-bank2readonly-apikey` | | **Access:** read-only |
| `n8n-google-clientid` | Google OAuth client | **Scope:** `https://www.googleapis.com/auth/gmail.readonly` |
| `n8n-google-clientsecret` | Google OAuth client | **Pair:** `n8n-google-clientid` |
| `obsidian-livesync-admin-password` | Generated password | |
| `obsidian-livesync-admin-username` | | |
| `opencode-server-password` | Generated password | |
| `porkbun-api-key` | Porkbun API credentials | **Setup:** enable API access for `skwig.party` |
| `porkbun-secret-key` | Porkbun API credentials | **Pair:** `porkbun-api-key` |
| `prowlarr-indexers` | | **Format:** [JSON example](#prowlarr-indexers) |
| `qbittorrent-admin-password-hash` | Generated password (qBittorrent PBKDF2 hash) | **Format:** payload inside `@ByteArray(...)` |
| `qbittorrent-admin-username` | | |
| `renovate-github-token` | GitHub | **Read/write:** contents, pull requests, issues |
| `runelite-smb-share-password` | | **Pair:** `runelite-smb-share-username` |
| `runelite-smb-share-username` | | **Access:** read-only on `Runelite_Bind` |
| `smb-share-password` | | **Pair:** `smb-share-username` |
| `smb-share-username` | | **Access:** mount `Homelab`, create volume directories |
| `sonarr-jellyfin-api-key` | Jellyfin API key | **Name:** `Sonarr` |
| `sonarr-qbittorrent-api-key` | | |
| `tailscale-auth-key` | Tailscale | |
| `todo-couchdb-admin-password` | Generated password | |
| `todo-couchdb-admin-username` | | |
| `todo-couchdb-password` | Generated password | |
| `vaultwarden-db-backup-accesskey` | Versity S3 credentials | **Bucket:** `vaultwarden-db-backup`<br>**Access:** read, write, list, delete |
| `vaultwarden-db-backup-connection-string` | OpenTofu (Azure Storage primary connection string) | |
| `vaultwarden-db-backup-sas` | OpenTofu (Azure Storage SAS) | **Scope:** Blob objects, HTTPS only<br>**Flags:** read, write, delete, list, add, create |
| `vaultwarden-db-backup-secretkey` | Versity S3 credentials | **Pair:** `vaultwarden-db-backup-accesskey` |
| `weave-password` | Generated password (bcrypt hash) | |
| `weave-username` | | |

### `prowlarr-indexers`

`priority` is optional (1–50; lower numbers rank higher).

Example with placeholders:

```json
{
  "indexers": [
    {
      "name": "Example Cardigann indexer",
      "enabled": false,
      "definition": "replace-with-definition-id",
      "priority": 25,
      "fields": {
        "username": "replace-with-username",
        "password": "replace-with-password"
      }
    }
  ]
}
```

### Manually created Kubernetes Secret

| Kubernetes Secret name | Source | Notes |
| --- | --- | --- |
| `external-secrets/azure-credentials` | OpenTofu (Microsoft Entra service principal) | **Keys:** `ClientID`, `ClientSecret`<br>**Role:** `Key Vault Secrets User`<br>**Setup:** [Getting started](#getting-started) |
