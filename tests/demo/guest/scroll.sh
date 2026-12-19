# The terminal of the blur recording: a screenful of sway's code, then a line at a time while /tmp/scroll exists
bat --paging=never --style=numbers --color=always --theme=Dracula /usr/share/demo-code/*.c | head -n 45
while :; do
	bat --paging=never --style=numbers --color=always --theme=Dracula /usr/share/demo-code/*.c | tail -n +46 |
		while IFS= read -r line; do
			until [ -e /tmp/scroll ]; do sleep 0.05; done
			printf '%s\n' "$line"
			sleep 0.5
		done
done
