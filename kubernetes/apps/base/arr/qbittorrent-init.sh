config=/config/qBittorrent/qBittorrent.conf
if [ -s "$config" ]; then
	exit 0
fi

mkdir -p /config/qBittorrent
temp_file=$(mktemp "$config.XXXXXX")
trap 'rm -f "$temp_file"' EXIT
sed '/^\[Preferences\]$/r /credentials/webui.conf' /defaults/qBittorrent.conf >"$temp_file"
mv "$temp_file" "$config"
