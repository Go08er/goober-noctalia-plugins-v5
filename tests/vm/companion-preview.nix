{ pkgs, noctaliaPackage, pluginRoot }:
# Renders the real Wall-in-One controls panel in a disposable NixOS guest
# against a fake `wall-in-one` and a fake `systemctl` that answer from the
# shared fixtures in wall-in-one/tests/companion_fixtures.py. One PNG per
# fixture, dark and light. Nothing here can reach the host's systemd user
# manager, session bus, Noctalia configuration or Wall-in-One profile: it all
# runs inside QEMU, and the shell's `systemctl` is the fake, which simulates
# the unit, logs every call and never executes the guest's real one.
let
  inherit (pkgs) lib;
  testUser = "vmtester";
  runtimeRoot = "/run/wio-preview";
  stateRoot = "/var/lib/wio-preview-host";
  guestRoot = "${stateRoot}/plugins";
  # World-writable exchange directory: the test (root) picks the fixture, the
  # fakes (running as the session user) log every invocation here.
  exchange = "/var/lib/wio-preview";
  panelId = "goober/wall-in-one:controls";
  serviceId = "goober/wall-in-one:control";

  source = lib.fileset.toSource {
    root = pluginRoot;
    fileset = lib.fileset.unions [
      (pluginRoot + "/catalog.toml")
      (pluginRoot + "/wall-in-one")
    ];
  };

  # Procedural stand-ins for wallpaper stills and the Release 2 thumbnails.
  media = pkgs.runCommand "wio-preview-media" { nativeBuildInputs = [ pkgs.imagemagick ]; } ''
    mkdir -p $out/thumbs
    magick -size 640x360 gradient:'#2f7a68'-'#0b2a33' \
      -fill '#3e8f4a' -draw 'ellipse 150,270 120,34 0,360' -draw 'ellipse 440,305 140,38 0,360' \
      -draw 'ellipse 540,190 86,24 0,360' -fill '#71c24f' -draw 'ellipse 320,235 74,42 0,360' \
      -fill '#f0f4d0' -draw 'circle 300,222 306,222' -draw 'circle 338,222 344,222' \
      -fill '#e88aa6' -draw 'circle 120,128 129,128' -draw 'circle 560,96 567,96' \
      $out/lily-pond-still.png
    magick -size 640x360 gradient:'#2b2350'-'#0d0a1d' \
      -fill '#f5b14a90' -draw 'circle 120,80 152,80' -draw 'circle 480,140 522,140' \
      -fill '#5f7bff80' -draw 'circle 300,250 342,250' -draw 'circle 566,300 598,300' \
      -fill '#ff6f9170' -draw 'circle 200,300 228,300' -draw 'circle 400,60 424,60' \
      $out/rainy-window-still.png
    magick -size 640x360 gradient:'#8fc7e8'-'#eef4f6' \
      -fill '#fff4c8' -draw 'circle 470,92 494,92' \
      -fill '#6f97ab' -draw 'polygon 0,360 140,190 260,300 400,160 640,320 640,360' \
      -fill '#4a6f82' -draw 'polygon 0,360 90,270 230,350 360,250 520,360' \
      $out/alpine-morning.png
    magick -size 640x360 gradient:'#3b2416'-'#120b08' \
      -fill '#f2b45a' -draw 'rectangle 250,150 390,262' \
      -fill '#3b2416' -draw 'rectangle 316,150 324,262' -draw 'rectangle 250,202 390,210' \
      -fill '#c9d6ff40' -draw 'line 60,0 20,360' -draw 'line 520,0 480,360' -draw 'line 600,0 560,360' \
      $out/cozy-cabin-still.png
    for still in lily-pond-still rainy-window-still cozy-cabin-still; do
      magick $out/$still.png -resize 192x108 $out/thumbs/''${still%-still}.png
    done
  '';

  fixtures = pkgs.runCommand "wio-preview-fixtures" { nativeBuildInputs = [ pkgs.python3 ]; } ''
    python3 ${source}/wall-in-one/tests/companion_fixtures.py $out ${media}
  '';

  # The fake app: `ctl status` answers from the current fixture; every other
  # invocation is only logged. Both executables live in one bin/ directory,
  # as the plugin derives the runtime as the override's sibling.
  fakeApp = pkgs.writeShellApplication {
    name = "wall-in-one";
    runtimeInputs = [ pkgs.coreutils pkgs.jq ];
    text = ''
      fixture="$(cat ${exchange}/fixture 2>/dev/null || printf mirrored)"
      printf '%s | %s\n' "$fixture" "$*" >> ${exchange}/calls.log
      if [[ "''${1:-}" == ctl && "''${2:-}" == status ]]; then
        code="$(jq -r .exit "${fixtures}/$fixture.json")"
        if [[ "$code" == 0 ]]; then
          cat "${fixtures}/$fixture.status"
          exit 0
        fi
        jq -r '.stderr // empty' "${fixtures}/$fixture.json" >&2
        exit "$code"
      fi
      [[ "''${1:-}" == ctl ]] && printf 'ok\n'
      exit 0
    '';
  };
  fakeRuntime = pkgs.writeShellApplication {
    name = "wall-in-one-service";
    runtimeInputs = [ pkgs.coreutils ];
    text = ''
      fixture="$(cat ${exchange}/fixture 2>/dev/null || printf mirrored)"
      printf '%s | service %s\n' "$fixture" "$*" >> ${exchange}/calls.log
    '';
  };
  fakeWall = pkgs.symlinkJoin { name = "fake-wall-in-one"; paths = [ fakeApp fakeRuntime ]; };

  # First on the shell's PATH, in place of any real user manager: answers
  # `show`, `start` and `reset-failed` for wall-in-one.service from the
  # current fixture, logs every call, and refuses anything else.
  fakeSystemctl = pkgs.writeShellApplication {
    name = "systemctl";
    runtimeInputs = [ pkgs.coreutils pkgs.jq ];
    text = ''
      fixture="$(cat ${exchange}/fixture 2>/dev/null || printf mirrored)"
      printf '%s | systemctl %s\n' "$fixture" "$*" >> ${exchange}/calls.log
      case "$*" in
        "--user show wall-in-one.service "*)
          cat "${fixtures}/$fixture.unit"
          ;;
        "--user start wall-in-one.service")
          code="$(jq -r '.start.exit // 0' "${fixtures}/$fixture.json")"
          jq -r '.start.stderr // empty' "${fixtures}/$fixture.json" >&2
          exit "$code"
          ;;
        "--user reset-failed wall-in-one.service")
          ;;
        *)
          printf '%s | UNEXPECTED systemctl %s\n' "$fixture" "$*" >> ${exchange}/calls.log
          exit 1
          ;;
      esac
    '';
  };

  config = pkgs.writeText "wio-preview-noctalia.toml" ''
    [shell]
    offline_mode = true
    telemetry_enabled = false
    setup_wizard_enabled = false
    clipboard_enabled = false

    [plugins]
    enabled = []
    auto_update = "none"
    source = []

    # No executable override: the packaged-unit path, as installed.
    [plugin_settings."goober/wall-in-one"]
    refresh_interval_seconds = 5

    [widget.wall]
    type = "goober/wall-in-one:wall-in-one"
    display_mode = "always"

    [bar.preview]
    start = []
    center = []
    end = ["wall"]
    reserve_space = false
    hover_highlight = false
  '';

  runner = pkgs.writeShellApplication {
    name = "wio-preview-run";
    runtimeInputs = [ fakeSystemctl fakeWall ] ++ [ pkgs.bash pkgs.coreutils pkgs.gawk pkgs.git pkgs.jq ];
    text = ''
      command -v systemctl > ${exchange}/systemctl-resolves-to
      mkdir -p "${guestRoot}" "${stateRoot}/state/noctalia" "${stateRoot}/data/noctalia"
      cp -R --no-preserve=ownership "${source}/." "${guestRoot}/"
      chmod -R u+w "${guestRoot}"
      git -C "${guestRoot}" init --initial-branch=main
      git -C "${guestRoot}" config user.name 'Companion preview'
      git -C "${guestRoot}" config user.email 'companion-preview@example.invalid'
      git -C "${guestRoot}" add .
      git -C "${guestRoot}" commit -m 'Isolated companion preview'
      touch "${stateRoot}/state/noctalia/.setup-complete"
      export NOCTALIA_CONFIG_HOME=/etc/wio-preview
      export NOCTALIA_STATE_HOME="${stateRoot}/state"
      export NOCTALIA_DATA_HOME="${stateRoot}/data"
      export XDG_CACHE_HOME="${stateRoot}/cache"
      export NOCTALIA_LOG_LEVEL=debug
      exec ${lib.getExe noctaliaPackage}
    '';
  };

  swayConfig = pkgs.writeText "wio-preview-sway.conf" ''
    xwayland disable
    output HEADLESS-1 mode 1600x1000 position 0 0
    output HEADLESS-2 mode 1280x800 position 1600 0
    exec ${lib.getExe runner}
  '';

  testPython = pkgs.python3.withPackages (p: [ p.pillow ]);
  # Crops a screenshot to the open panel: the pixels that differ from the
  # same mode's panel-closed baseline below the bar, plus the bar above them.
  crop = pkgs.writeText "wio-preview-crop.py" ''
    import sys
    from PIL import Image, ImageChops
    shot, base, target = sys.argv[1:4]
    image = Image.open(shot).convert("RGB")
    diff = ImageChops.difference(image, Image.open(base).convert("RGB")).convert("L")
    mask = diff.point(lambda value: 255 if value > 10 else 0)
    mask.paste(0, (0, 0, image.width, 48))
    box = mask.getbbox()
    assert box is not None, f"{shot}: the panel is not on this output"
    left, _top, right, bottom = box
    margin = 16
    region = (max(0, left - margin), 0, min(image.width, right + margin), min(image.height, bottom + margin))
    image.crop(region).save(target)
    print(f"{target}: {region[2] - region[0]}x{region[3] - region[1]}")
  '';
in
pkgs.testers.runNixOSTest {
  name = "wall-in-one-companion-preview";
  nodes.machine = { pkgs, ... }: {
    users.users.${testUser} = { isNormalUser = true; uid = 1000; home = "/home/${testUser}"; };
    services.dbus.enable = true;
    hardware.graphics.enable = true;
    fonts.packages = [ pkgs.dejavu_fonts ];
    environment.etc."wio-preview/noctalia/config.toml".source = config;
    environment.systemPackages = [ noctaliaPackage pkgs.grim ];
    systemd.tmpfiles.rules = [ "d ${exchange} 0777 root root -" ];
    systemd.services.wio-preview-session = {
      wantedBy = [ "multi-user.target" ];
      after = [ "dbus.service" "systemd-user-sessions.service" "systemd-tmpfiles-setup.service" ];
      requires = [ "dbus.service" ];
      path = [ pkgs.dbus pkgs.bash ];
      environment = {
        HOME = "/home/${testUser}";
        XDG_RUNTIME_DIR = runtimeRoot;
        WLR_BACKENDS = "headless";
        WLR_HEADLESS_OUTPUTS = "2";
        WLR_RENDERER = "pixman";
        WLR_LIBINPUT_NO_DEVICES = "1";
        LIBGL_ALWAYS_SOFTWARE = "1";
      };
      serviceConfig = {
        User = testUser;
        Group = "users";
        RuntimeDirectory = "wio-preview";
        RuntimeDirectoryMode = "0700";
        StateDirectory = "wio-preview-host";
        ExecStart = "${pkgs.dbus}/bin/dbus-run-session -- ${lib.getExe pkgs.sway} --unsupported-gpu --config ${swayConfig}";
        KillMode = "control-group";
        TimeoutStopSec = 5;
      };
    };
    virtualisation = { cores = 2; memorySize = 2048; };
  };
  testScript = ''
    import json
    import os
    import pathlib
    import shlex

    start_all()
    machine.wait_for_unit("wio-preview-session.service")
    machine.wait_until_succeeds("find ${runtimeRoot} -maxdepth 1 -name 'noctalia-wayland-*.sock' | grep -q .")
    socket = machine.succeed("find ${runtimeRoot} -maxdepth 1 -name 'noctalia-wayland-*.sock' -print -quit").strip()
    display = pathlib.Path(socket).name.removeprefix("noctalia-").removesuffix(".sock")
    clean = "HOME=/home/${testUser} PATH=/run/current-system/sw/bin"
    command = "runuser -u ${testUser} -- env -i " + clean + " XDG_RUNTIME_DIR=${runtimeRoot} WAYLAND_DISPLAY=" + shlex.quote(display)
    journal = "journalctl -u wio-preview-session.service -b --no-pager"
    out = pathlib.Path(os.environ["out"])

    def msg(arguments):
        return machine.succeed(command + " ${lib.getExe noctaliaPackage} msg " + arguments).strip()

    def settle(arguments, readback, expected):
        # The pinned CLI can acknowledge with an empty reply on its read
        # timeout; one read-only query must then confirm the outcome.
        response = msg(arguments)
        assert not response or response.startswith("ok"), f"{arguments}: {response!r}"
        machine.wait_until_succeeds(command + " ${lib.getExe noctaliaPackage} msg " + readback + " | grep -qx " + shlex.quote(expected))

    def set_mode(mode):
        if msg("theme-mode-get") != mode:
            settle("theme-mode-set " + mode, "theme-mode-get", mode)
            machine.sleep(1)

    def set_fixture(name):
        machine.succeed(f"printf '%s\\n' {name} > ${exchange}/fixture")

    def calls_since(mark):
        lines = machine.succeed("cat ${exchange}/calls.log 2>/dev/null || true").splitlines()
        return lines[mark:]

    def call_count():
        return int(machine.succeed("cat ${exchange}/calls.log 2>/dev/null | wc -l").strip())

    def wait_for_call(mark, needle):
        machine.wait_until_succeeds(
            f"tail -n +{mark + 1} ${exchange}/calls.log | grep -qF " + shlex.quote(needle), timeout=30
        )

    def shoot(path, output):
        machine.succeed(command + f" ${lib.getExe pkgs.grim} -o {output} " + path)

    # The pinned host's own linter accepts the plugin as shipped.
    machine.wait_until_succeeds("test -f ${guestRoot}/wall-in-one/plugin.toml")
    machine.succeed("runuser -u ${testUser} -- env -i " + clean + " ${lib.getExe noctaliaPackage} plugins lint ${guestRoot}/wall-in-one")

    # The shell's `systemctl` is the fake, never the guest's real one.
    assert machine.succeed("cat ${exchange}/systemctl-resolves-to").strip() == "${fakeSystemctl}/bin/systemctl"

    # Enable against a healthy fixture, so loading the plugin never starts
    # anything: the startup probe finds a runtime already answering.
    set_fixture("two-outputs")
    assert msg("plugins source add preview git file://${guestRoot}") == "ok"
    assert msg("plugins enable goober/wall-in-one").startswith("ok")
    machine.wait_until_succeeds(journal + " | grep -F " + shlex.quote("started service '${serviceId}'"))
    wait_for_call(0, "two-outputs | ctl status")
    machine.sleep(2)

    # Panel-closed baselines for cropping, on both outputs.
    outputs = ("HEADLESS-1", "HEADLESS-2")
    for mode in ("dark", "light"):
        set_mode(mode)
        for output in outputs:
            shoot(f"/tmp/baseline-{output}-{mode}.png", output)
    set_mode("dark")

    settle("panel-open ${panelId}", "status | ${pkgs.jq}/bin/jq -r .activePanelId", "${panelId}")
    machine.sleep(1)
    # The panel opens on the focused output; find it once.
    panel_output = None
    for output in outputs:
        shoot("/tmp/probe.png", output)
        if machine.execute(f"${testPython}/bin/python ${crop} /tmp/probe.png /tmp/baseline-{output}-dark.png /tmp/probe-crop.png")[0] == 0:
            panel_output = output
            break
    assert panel_output is not None, "the panel is on neither output"

    order = machine.succeed("cat ${fixtures}/order").split()
    assert len(order) == int(machine.succeed("ls ${fixtures}/*.json | wc -l")), order
    # Where the plugin looks for the app's locks, from the session's own
    # environment (HOME=/home/${testUser}, no XDG_STATE_HOME).
    lock_paths = {
        "runtime-guard": "${runtimeRoot}/wall-in-one-runtime.sock.lock",
        "deployed-upgrade": "/home/${testUser}/.local/state/wall-in-one/.deployed-upgrade-v1.json.mutation.lock",
        "profile": "/home/${testUser}/.local/state/wall-in-one/.legacy-migration-v1.json.mutation.lock",
    }

    def count_since(mark, needle):
        return sum(1 for line in calls_since(mark) if needle in line)

    captured = []
    windows = {}
    for index, name in enumerate(order, start=1):
        detail = json.loads(machine.succeed(f"cat ${fixtures}/{name}.json"))
        target = detail.get("settle") or {}
        if detail.get("lock"):
            # Another process holds the lock, as the app's upgrade would.
            path = lock_paths[detail["lock"]]
            script = f"mkdir -p $(dirname {shlex.quote(path)}) && (flock -x {shlex.quote(path)} sleep 600 >/dev/null 2>&1 &)"
            machine.succeed("runuser -u ${testUser} -- sh -c " + shlex.quote(script))
            machine.wait_until_succeeds("grep -q FLOCK /proc/locks")
        set_fixture(name)
        mark = call_count()
        msg("plugin ${serviceId} all refresh")
        wait_for_call(mark, f"{name} | ctl status")
        if target:
            # Look now, rather than wait out a backoff left from the last
            # fixture; this is the service's own explicit-launch path.
            msg("plugin ${serviceId} all launch")
            wait_for_call(mark, f"{name} | systemctl --user show")
            if target.get("starts"):
                wait_for_call(mark, f"{name} | systemctl --user start")
                # The failed start is followed by a fresh look at the unit.
                machine.wait_until_succeeds(
                    f"test $(tail -n +{mark + 1} ${exchange}/calls.log | grep -cF {shlex.quote(name + ' | systemctl --user show')}) -ge 2",
                    timeout=30,
                )
            if detail.get("lock"):
                # Several of the 5-second lock checks pass without a start.
                machine.sleep(20)
        machine.sleep(2)
        assert json.loads(msg("status"))["activePanelId"] == "${panelId}", f"{name}: the panel closed"
        for mode in ("dark", "light"):
            set_mode(mode)
            machine.sleep(1)
            full = f"/tmp/full-{index:02d}-{name}-{mode}.png"
            shot = f"/tmp/{index:02d}-{name}-{mode}.png"
            shoot(full, panel_output)
            machine.succeed(f"${testPython}/bin/python ${crop} {full} /tmp/baseline-{panel_output}-{mode}.png {shot}")
            machine.copy_from_machine(shot)
            machine.copy_from_machine(full, "full")
            captured.append({"fixture": name, "title": detail["title"], "mode": mode, "png": pathlib.Path(shot).name})
        set_mode("dark")
        windows[name] = (mark, call_count())
    # Released only now: a lock check running between fixtures must not
    # find it free and start the unit under the next fixture's name.
    # By process name: a -f pattern would also match this very shell. flock
    # runs `sleep` with the locked descriptor, so both go.
    machine.succeed("pkill -x flock || true; pkill -f '^sleep 600$' || true")

    # Proof that nothing reached a real user manager, and that starts happened
    # only where they belong.
    calls = machine.succeed("cat ${exchange}/calls.log").splitlines()
    assert not any("UNEXPECTED" in line for line in calls), [line for line in calls if "UNEXPECTED" in line]
    allowed = (
        "systemctl --user show wall-in-one.service ",
        "systemctl --user start wall-in-one.service",
        "systemctl --user reset-failed wall-in-one.service",
    )
    for line in calls:
        command_line = line.split(" | ", 1)[1]
        if command_line.startswith("systemctl"):
            assert command_line.startswith(allowed), f"unexpected systemctl call: {line}"

    def window(name, needle):
        start, end = windows[name]
        return [line for line in calls[start:end] if line.startswith(name + " | ") and needle in line]

    for name in order:
        starts = window(name, "systemctl --user start")
        expected = (json.loads(machine.succeed(f"cat ${fixtures}/{name}.json")).get("settle") or {}).get("starts", 0)
        assert len(starts) == expected, f"{name}: {len(starts)} starts, expected {expected}"
    assert window("updating", "systemctl --user show"), "the upgrade fixture never inspected the unit"
    # The packaged unit owns its own preflight: no direct runtime ever ran.
    assert not any("--wait-for-config" in line or "--service-startup-prepare" in line for line in calls)

    (out / "calls.log").write_text("\n".join(calls) + "\n")
    (out / "preview.json").write_text(json.dumps({
        "panel": "${panelId}",
        "host": "${noctaliaPackage.name}",
        "output": panel_output,
        "fake_executable": "${fakeWall}/bin/wall-in-one",
        "systemctl_on_path": "${fakeSystemctl}/bin/systemctl",
        "screenshots": captured,
        "starts": {name: len(window(name, "systemctl --user start")) for name in order},
    }, indent=2) + "\n")

    logs = machine.succeed(journal)
    (out / "session.log").write_text(logs)
    for forbidden in ("ignoring plugin 'goober/", "[luau] ERR", "[glyph] missing glyph", "undeclared setting",
                      "has no prop", "unknown color", "unknown control type", "unknown fontWeight",
                      "unknown button variant", "unknown controlSize", "unknown align", "unknown justify"):
        assert forbidden not in logs, f"unexpected log marker: {forbidden}"
  '';
}
