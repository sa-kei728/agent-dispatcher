# systemd runs this after a Worker ended, however it ended. The variables come from systemd.
printf '%s %s %s\n' "$SERVICE_RESULT" "$EXIT_CODE" "$EXIT_STATUS" > "$1.new" && mv "$1.new" "$1"
