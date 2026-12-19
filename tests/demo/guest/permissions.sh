# The terminal of the recordings: a command, as if typed, and what it prints
prompt='\e[1;35m~\e[0m \e[35m❯\e[0m '
printf "$prompt%s\n" "cat /etc/sway/permissions"
bat --paging=never --style=plain --color=always --theme=Dracula -l nginx /etc/sway/permissions
printf "$prompt"
exec sleep infinity
