--!nonstrict
-- Update, Clean and Optimize: each opens a terminal that shows the user's own
-- command and waits for Enter before it runs.

local PROFILES = "/nix/var/nix/profiles"
-- A new terminal needs a moment before it can be found among the processes.
local OPENING_SECONDS = 3

-- Runs the command as the user's own terminal would, so aliases work; bash stands
-- in for a shell we don't know. Without this part, or any such shell, `sh` runs it.
local OWN_SHELL = [[case ${SHELL##*/} in bash | zsh | fish) own=$SHELL ;; *) own=bash ;; esac
for shell in "$own" bash; do
command -v "$shell" >/dev/null && { $3 "$shell" -ic "$1"; exit; }
done]]

-- An interactive shell takes the terminal for itself; `set -m` makes this one
-- take it back for the last Enter. When the window closes, only the step that runs
-- would end; `setpriv` ends each shell with its parent, so no later step begins.
-- Ctrl+Z would end the command too: nobody could take it up again.
-- Only while the command waits or runs does a process carry "hue-update" as a
-- word of its own, so that is what a second click looks for. The text here
-- must never have that word: `$hue-update` is joined by the shell. The last
-- `exit` keeps that process until the command has ended.
local SCRIPT = [[hue=hue
set -m
stty susp undef 2>/dev/null
tied="setpriv --pdeathsig HUP"; $tied sh -c : 2>/dev/null || tied=
$tied sh -c 'printf "\n  %%s\n\n%%s" "$1" "$2"; read -r _ || exit
%s
eval "$1"
exit $?' "$hue-%s" %s %s "$tied"
code=$?
noctalia msg plugin goober/hydra-update-examiner:status all status >/dev/null 2>&1
case $code in 0) end=%s ;; 127) end=%s ;; *) end=%s"$code." ;; esac
printf "\n%%s %%s" "$end" %s
read -r _]]

local M = {}

M.UPDATE = { name = "update", glyph = "download", setting = "update_command" }
M.CLEAN = { name = "clean", glyph = "trash", setting = "clean_command" }
M.OPTIMIZE = { name = "optimize", glyph = "stack-2", setting = "optimize_command" }

local opened = {} -- when each was last started

local function quote(text)
    return "'" .. text:gsub("'", "'\\''") .. "'"
end

function M.command(job)
    return noctalia.string.trim(tostring(noctalia.getConfig(job.setting) or ""))
end

function M.script(job, command)
    return string.format(
        SCRIPT,
        if noctalia.getConfig("use_my_shell") ~= false then OWN_SHELL else "",
        job.name,
        quote(command),
        quote(noctalia.tr("terminal.ask")),
        quote(noctalia.tr("terminal.done")),
        quote(noctalia.tr("terminal.not_found", { setting = noctalia.tr("settings." .. job.setting .. ".label") })),
        quote(noctalia.tr("terminal.stopped") .. " "),
        quote(noctalia.tr("terminal.close"))
    )
end

-- What Clean will remove, as far as the links in the profile folder tell.
local function cleaning(command)
    local keep = tonumber(command:match("%-%-delete%-generations %+(%d+)"))
    local versions = 0
    for _, name in noctalia.listDir(PROFILES) or {} do
        if name:match("^system%-%d+%-link$") then
            versions += 1
        end
    end
    if keep == nil or versions == 0 or not command:find(PROFILES .. "/system", 1, true) then
        return noctalia.tr("clean.space")
    elseif versions > keep then
        return noctalia.trp("clean.removes", versions - keep, { keep = keep })
    end
    return noctalia.trp("clean.nothing_old", versions)
end

-- What a click does, for the tooltip.
function M.describe(job, status)
    local command = M.command(job)
    if command == "" then
        return noctalia.tr("jobs.no_command")
    end
    local does
    if job.name == "clean" then
        does = cleaning(command)
    elseif job.name == "optimize" then
        does = noctalia.tr("jobs.optimize_does")
    elseif status.ready then
        does = noctalia.tr("jobs.update_ready")
    elseif status.ready == nil or status.offline then
        does = noctalia.tr("jobs.update_unknown")
    else
        does = noctalia.tr("jobs.update_idle")
    end
    return does .. "\n" .. noctalia.tr("jobs.runs", { command = command })
end

function M.run(job)
    local command = M.command(job)
    if command == "" then
        return noctalia.openSettings()
    end
    local label = noctalia.tr("jobs." .. job.name)
    local last = opened[job.name]
    if last ~= nil and os.clock() - last < OPENING_SECONDS then
        return
    end
    opened[job.name] = os.clock()
    noctalia.processMatches(function(found)
        if found then
            noctalia.notify(label, noctalia.tr("jobs.already_open"))
        elseif not noctalia.runInTerminal(M.script(job, command)) then
            noctalia.notifyError(label, noctalia.tr("jobs.no_terminal"))
        end
    end, ` hue-{job.name} `)
end

return M
