{
  pkgs,
  noctaliaPackage,
  pluginRoot,
}:

let
  inherit (pkgs) lib;

  testUser = "vmtester";
  runtimeRoot = "/run/noctalia-vm";
  stateRoot = "/var/lib/noctalia-vm";
  cacheRoot = "/var/cache/noctalia-vm";
  guestPluginRoot = "${stateRoot}/plugin-source";
  sourceName = "vm-git";
  sourceUrl = "file://${guestPluginRoot}";
  clonedRepoRoot = "${stateRoot}/state/noctalia/plugins/sources/${sourceName}/repo";
  materializedPluginRoot = "${stateRoot}/state/noctalia/plugins/materialized/${sourceName}/hydra-update-examiner";
  pluginId = "goober/hydra-update-examiner";
  serviceId = "${pluginId}:status";
  widgetId = "${pluginId}:hydra";
  inherit (lib.importTOML (pluginRoot + "/hydra-update-examiner/plugin.toml")) version;
  serviceFile = "service-${version}.luau";

  pluginSource = lib.fileset.toSource {
    root = pluginRoot;
    fileset = lib.fileset.unions [
      (pluginRoot + "/catalog.toml")
      (pluginRoot + "/hydra-update-examiner")
    ];
  };

  fakeXdgOpen = pkgs.writeShellApplication {
    name = "xdg-open";
    text = ''
      if [[ "$#" -ne 1 ]]; then
        printf 'expected one URL, received %s arguments\n' "$#" >&2
        exit 2
      fi
      printf '%s\n' "$1" >> /tmp/noctalia-vm-xdg-open.log
    '';
  };

  noctaliaRuntimePackages = [
    fakeXdgOpen
    pkgs.bash
    pkgs.coreutils
    pkgs.foot
    pkgs.git
  ];

  vmConfig = pkgs.writeText "noctalia-vm-config.toml" ''
    [shell]
    offline_mode = false
    telemetry_enabled = false
    setup_wizard_enabled = false
    clipboard_enabled = false
    settings_show_advanced = false

    [plugins]
    enabled = []
    auto_update = "none"
    source = []

    [plugin_settings."${pluginId}"]
    channel_preset = "nixos-unstable"
    refresh_interval_minutes = 60
    close_threshold = 90
    update_command = "echo updated >> /tmp/updates; while ! test -e /tmp/update-may-end; do sleep 0.1; done"

    [widget.hydra-readiness]
    type = "${widgetId}"
    display_mode = "on_hover"
    running_color = "tertiary"
    stalled_color = "error"
    close_color = "primary"
    launched_color = "primary"
    running_glyph = "server"
    stalled_glyph = "alert-circle"
    close_glyph = "rocket"
    launched_glyph = "circle-check"

    [widget.hydra-override]
    type = "${widgetId}"
    display_mode = "icon_only"
    running_color = "secondary"
    stalled_color = "error"
    close_color = "tertiary"
    launched_color = "secondary"
    running_glyph = "server-bolt"
    stalled_glyph = "server-off"
    close_glyph = "server-spark"
    launched_glyph = "rocket"

    [bar.hydra-test]
    start = ["hydra-override"]
    center = ["hydra-readiness"]
    end = []
    reserve_space = false
    hover_highlight = false
  '';

  runner = pkgs.writeShellApplication {
    name = "noctalia-vm-run";
    runtimeInputs = noctaliaRuntimePackages;
    text = ''
      install -d -m 0755 \
        "${guestPluginRoot}" \
        "${stateRoot}/state/noctalia" \
        "${stateRoot}/data/noctalia" \
        "${cacheRoot}/noctalia"
      cp -R --no-preserve=ownership "${pluginSource}/." "${guestPluginRoot}/"
      chmod -R u+w "${guestPluginRoot}"
      git -C "${guestPluginRoot}" init --initial-branch=main
      git -C "${guestPluginRoot}" config user.name "Noctalia VM Test"
      git -C "${guestPluginRoot}" config user.email "noctalia-vm@example.invalid"
      git -C "${guestPluginRoot}" add .
      git -C "${guestPluginRoot}" commit -m "VM plugin source fixture"
      touch "${stateRoot}/state/noctalia/.setup-complete"

      export NOCTALIA_CONFIG_HOME=/etc/noctalia-vm
      export NOCTALIA_STATE_HOME="${stateRoot}/state"
      export NOCTALIA_DATA_HOME="${stateRoot}/data"
      export XDG_CACHE_HOME="${cacheRoot}"
      export NOCTALIA_LOG_LEVEL=debug
      export TERMINAL=foot

      exec "${lib.getExe noctaliaPackage}"
    '';
  };

  swayConfig = pkgs.writeText "noctalia-vm-sway.conf" ''
    xwayland disable
    output HEADLESS-1 mode 1280x720
    exec ${lib.getExe runner}
  '';

in
pkgs.testers.runNixOSTest (
  { ... }:
  {
    name = "noctalia-hydra-plugin-vm";

    nodes.machine =
      { pkgs, ... }:
      {
        imports = [ ./fake-hydra.nix ];

        users.users.${testUser} = {
          isNormalUser = true;
          uid = 1000;
          home = "/home/${testUser}";
          createHome = true;
        };

        services.dbus.enable = true;
        hardware.graphics.enable = true;
        fonts.packages = [ pkgs.dejavu_fonts ];

        environment = {
          etc."noctalia-vm/noctalia/config.toml".source = vmConfig;
          systemPackages = [
            noctaliaPackage
            pkgs.grim
            pkgs.jq
            pkgs.procps
          ];
        };

        systemd.services.noctalia-vm-session = {
          description = "Isolated Noctalia v5 plugin test session";
          # dbus-run-session resolves dbus-daemon through PATH, and Sway's
          # `exec` command resolves a shell before launching the runner.
          path = [
            pkgs.dbus
            pkgs.bash
          ];
          wantedBy = [ "multi-user.target" ];
          after = [
            "dbus.service"
            "fake-hydra.service"
            "systemd-user-sessions.service"
          ];
          requires = [ "dbus.service" ];
          environment = {
            HOME = "/home/${testUser}";
            XDG_RUNTIME_DIR = runtimeRoot;
            WLR_BACKENDS = "headless";
            WLR_HEADLESS_OUTPUTS = "1";
            WLR_RENDERER = "pixman";
            WLR_LIBINPUT_NO_DEVICES = "1";
            LIBGL_ALWAYS_SOFTWARE = "1";
          };
          serviceConfig = {
            User = testUser;
            Group = "users";
            RuntimeDirectory = "noctalia-vm";
            RuntimeDirectoryMode = "0700";
            StateDirectory = "noctalia-vm";
            CacheDirectory = "noctalia-vm";
            ExecStart =
              "${pkgs.dbus}/bin/dbus-run-session -- "
              + "${lib.getExe pkgs.sway} --unsupported-gpu --config ${swayConfig}";
            KillMode = "control-group";
            TimeoutStopSec = 5;
          };
        };

        virtualisation = {
          cores = 2;
          memorySize = 2048;
        };
      };

    testScript = ''
      import pathlib
      import shlex

      journal = "journalctl -u noctalia-vm-session.service -b --no-pager"

      def wait_log(text: str):
          machine.wait_until_succeeds(
              f"{journal} | grep -F -- {shlex.quote(text)}", timeout=60
          )

      start_all()
      machine.wait_for_unit("multi-user.target")
      machine.wait_for_unit("noctalia-vm-session.service")
      machine.wait_until_succeeds(
          "find ${runtimeRoot} -maxdepth 1 -type s "
          "-name 'noctalia-wayland-*.sock' | grep -q ."
      )

      socket_path = machine.succeed(
          "find ${runtimeRoot} -maxdepth 1 -type s "
          "-name 'noctalia-wayland-*.sock' -print -quit"
      ).strip()
      socket_name = pathlib.Path(socket_path).name
      display = socket_name.removeprefix("noctalia-").removesuffix(".sock")
      clean_environment = (
          "HOME=/home/${testUser} "
          "PATH=/run/current-system/sw/bin "
          "XDG_DATA_HOME=/home/${testUser}/.local/share "
          "XDG_DATA_DIRS=/run/current-system/sw/share"
      )
      ipc_environment = (
          f"{clean_environment} "
          "XDG_RUNTIME_DIR=${runtimeRoot} "
          f"WAYLAND_DISPLAY={shlex.quote(display)}"
      )

      def noctalia_command(arguments: str) -> str:
          return (
              "runuser -u ${testUser} -- env -i "
              f"{ipc_environment} "
              "${lib.getExe noctaliaPackage} msg "
              f"{arguments}"
          )

      def noctalia_msg(arguments: str) -> str:
          return machine.succeed(noctalia_command(arguments))

      def wtype(arguments: str) -> str:
          return machine.succeed(
              "runuser -u ${testUser} -- env -i "
              f"{ipc_environment} "
              "${lib.getExe pkgs.wtype} "
              f"{arguments}"
          )

      def press(button: int):
          """Open the panel and press one of its six buttons with the keyboard."""
          assert noctalia_msg("panel-open ${pluginId}:actions").strip() == "ok"
          machine.sleep(2)
          wtype("-k Tab " * button + "-k Return")
          machine.sleep(1)

      def picture(name: str, region: str = "0,0 1280x720") -> str:
          path = f"/tmp/noctalia-hydra-{name}.png"
          machine.succeed(
              "runuser -u ${testUser} -- env -i "
              f"{ipc_environment} "
              f"${lib.getExe pkgs.grim} -g '{region}' {path}"
          )
          machine.copy_from_machine(path)
          return path

      def pixels(path: str, color: str) -> int:
          """How many pixels of a picture have this color of the built-in palette."""
          return int(machine.succeed(
              f"${lib.getExe pkgs.imagemagick} {path} -fuzz 1% -fill white -opaque '{color}' "
              "-fill black +opaque white -format '%[fx:round(mean*w*h)]' info:"
          ))

      def installed(version: str):
          machine.succeed(
              "mkdir -p /nix/var/nix/profiles/system && "
              f"echo {version} > /nix/var/nix/profiles/system/nixos-version"
          )

      PRIMARY, SECONDARY, TERTIARY = "#f7e9a8", "#b3b8ed", "#a0ddc0"
      LEFT, CENTER = "20,0 300x40", "540,0 200x40"

      wait_log("layer-shell=yes")
      installed("27.05.20261201.ccccccc")

      machine.succeed(
          "runuser -u ${testUser} -- env -i "
          f"{clean_environment} "
          "${lib.getExe noctaliaPackage} plugins lint "
          "${guestPluginRoot}/hydra-update-examiner"
      )
      machine.succeed(
          "runuser -u ${testUser} -- env -i "
          f"{clean_environment} "
          "${lib.getExe noctaliaPackage} config validate "
          "/etc/noctalia-vm/noctalia/config.toml"
      )

      # Exercise the same source-add and enable path used for a GitHub source,
      # but clone a deterministic in-guest file:// repository instead.
      assert "${sourceName}" not in noctalia_msg("plugins source list")
      machine.fail("test -e ${clonedRepoRoot}/.git")
      assert "${pluginId}" not in noctalia_msg("plugins list")

      assert noctalia_msg(
          "plugins source add ${sourceName} git ${sourceUrl}"
      ).strip() == "ok"
      assert (
          "${sourceName} git ${sourceUrl}"
          in noctalia_msg("plugins source list")
      )
      # `plugins list` is intentionally local-only and must not clone on the
      # main loop. Enabling performs the network-capable catalog resolution.
      assert "${pluginId}" not in noctalia_msg("plugins list")
      machine.fail("test -e ${clonedRepoRoot}/.git")

      enable_result = noctalia_msg("plugins enable ${pluginId}").strip()
      assert enable_result.startswith("ok"), enable_result

      wait_log("adding plugin source '${sourceName}' (${sourceUrl})")
      wait_log("enabling plugin '${pluginId}' (resolved + exported")
      wait_log("loaded plugin '${pluginId}' (3 entries)")
      wait_log('creating #0 "hydra-test"')
      wait_log("started service '${serviceId}'")
      wait_log("${serviceFile}")
      wait_log("widget.luau")

      machine.wait_until_succeeds(
          "test -d ${clonedRepoRoot}/.git && "
          "test -f ${materializedPluginRoot}/plugin.toml"
      )
      # Check the resulting source identity, not the host's exact git argv
      # debug message (5.1 adds an explicit --origin argument).
      assert machine.succeed(
          "runuser -u ${testUser} -- ${lib.getExe pkgs.git} "
          "-C ${clonedRepoRoot} config --get remote.origin.url"
      ).strip() == "${sourceUrl}"
      # A git source is catalog-driven: the cache has no checkout, so discovery
      # must read catalog.toml from the repository root via git-show before the
      # plugin subdirectory can be exported to the materialized runtime tree.
      machine.succeed(
          "runuser -u ${testUser} -- ${lib.getExe pkgs.git} "
          "-C ${clonedRepoRoot} "
          "cat-file -e HEAD:catalog.toml"
      )
      machine.fail("test -e ${clonedRepoRoot}/catalog.toml")
      machine.succeed(
          "test ! -e ${materializedPluginRoot}/catalog.toml && "
          "test -f ${materializedPluginRoot}/widget.luau && "
          "test -f ${materializedPluginRoot}/panel.luau && "
          "test -f ${materializedPluginRoot}/${serviceFile}"
      )

      plugin_list = noctalia_msg("plugins list")
      assert "${pluginId} [${sourceName}] ${version} enabled" in plugin_list
      assert "incompatible" not in plugin_list

      assert noctalia_msg(
          "plugin ${serviceId} all force-refresh"
      ).strip() == "ok: dispatched 1"
      # The answer came over Noctalia's own HTTPS, naming the plugin, and is
      # kept in the plugin's data folder.
      machine.wait_until_succeeds(
          "jq -e '.entry.evaluation.id == 4242' "
          "${stateRoot}/state/noctalia/plugins/data/${pluginId}/state.json"
      )
      machine.succeed(
          "grep -F 'hydra.nixos.org/jobset/nixos/unstable/evals "
          "hydra-update-examiner/${version} (+https://github.com/Go08er/goober-noctalia-plugins-v5)' "
          "/tmp/hydra-requests"
      )
      # A published evaluation has no gate left to ask about.
      machine.fail("grep -E '/job/|/build/' /tmp/hydra-requests")

      # The channel is newer than what is installed. Each placement shows that
      # in its own colors.
      machine.sleep(1)
      center, left = picture("ready", CENTER), picture("ready-left", LEFT)
      assert pixels(center, PRIMARY) > 50 and pixels(center, SECONDARY) == 0
      assert pixels(left, SECONDARY) > 50 and pixels(left, PRIMARY) == 0

      # The next evaluation: one of its ten blockers is left.
      machine.succeed("touch /tmp/hydra-building")
      assert noctalia_msg(
          "plugin ${serviceId} all force-refresh"
      ).strip() == "ok: dispatched 1"
      machine.wait_until_succeeds(
          "jq -e '.entry.evaluation.id == 4343 and .entry.gate.parts.total == 10' "
          "${stateRoot}/state/noctalia/plugins/data/${pluginId}/state.json"
      )

      # The same command as a click on the widget.
      panel_result = noctalia_msg("panel-toggle ${pluginId}:actions").strip()
      assert panel_result.startswith("ok"), panel_result
      wait_log("panel.luau")
      machine.sleep(2)
      assert pixels(picture("panel", "0,50 1280x670"), PRIMARY) > 1000
      assert noctalia_msg("panel-close").strip() == "ok"

      press(2)
      machine.wait_until_succeeds(
          "grep -Fx 'https://hydra.nixos.org/jobset/nixos/unstable/evals' "
          "/tmp/noctalia-vm-xdg-open.log"
      )

      # Update opens a terminal, waits for Enter, and never starts twice. The
      # brackets keep this search from finding itself.
      running = "pgrep -f ' hue-[u]pdate '"
      press(4)
      machine.wait_until_succeeds(running)
      machine.sleep(4)
      picture("terminal")
      press(4)
      assert machine.succeed("pgrep -xc foot").strip() == "1"
      machine.fail("test -e /tmp/updates")
      wtype("-k Return")
      machine.wait_until_succeeds("grep -Fx updated /tmp/updates")
      machine.sleep(3)
      press(4)
      assert machine.succeed("pgrep -xc foot").strip() == "1"
      machine.succeed(running)
      # When it ends, HUE reads the installed version again: up to date.
      installed("27.05.20261222.aaaaaaa")
      machine.succeed("touch /tmp/update-may-end")
      machine.wait_until_fails(running)
      machine.sleep(2)
      wtype("-k Return")
      machine.wait_until_fails("pgrep -x foot")
      assert machine.succeed("cat /tmp/updates") == "updated\n"
      hover_hidden = picture("hover-hidden", CENTER)
      assert pixels(hover_hidden, TERTIARY) > 50 and pixels(hover_hidden, PRIMARY) == 0

      # The headless Sway backend has no physical pointer. Exercise the exact
      # production callback by hot-reloading the guest copy with a direct
      # onHover(true) invocation, which shows the number of blockers left.
      machine.succeed(
          "echo 'onHover(true)' >> ${materializedPluginRoot}/widget.luau"
      )
      wait_log("hot reload: reloaded 'widget.luau'")
      machine.sleep(1)
      hover_visible = picture("hover-visible", CENTER)
      machine.fail(f"cmp -s {hover_hidden} {hover_visible}")

      machine.succeed(
          "printf '\\n-- VM service hot-reload probe\\n' >> "
          "${materializedPluginRoot}/${serviceFile}"
      )
      wait_log("hot reload: reloaded service '${serviceId}'")
      machine.succeed(
          "echo '-- VM panel hot-reload probe' >> "
          "${materializedPluginRoot}/panel.luau"
      )
      wait_log("hot reload: reloaded 'panel.luau'")
      machine.sleep(1)
      picture("vm")

      press(3)
      picture("settings")

      # The native searchable glyph selector is attached by Noctalia to
      # widget-scoped `type = "glyph"` controls. Open the center placement's
      # editor and capture its glyph controls.
      assert noctalia_msg(
          "settings-open-widget hydra-test hydra-readiness"
      ).strip() == "ok"
      machine.sleep(1)
      widget_settings = picture("widget-settings")

      # Open the first glyph control's native searchable selector. The sheet
      # starts without keyboard focus; the first pass verifies the streamlined
      # widget surface before opening its first native glyph picker.
      for _ in range(11):
          wtype("-k Tab")
      wtype("-k Return")
      # Noctalia 5.1 renders this dialog inside Settings, not in the older
      # 568x570 popup surface. Verify rendered search behavior below instead
      # of waiting for a surface-size debug message that no longer exists.
      machine.sleep(1)
      glyph_picker = picture("glyph-picker")
      machine.fail(f"cmp -s {widget_settings} {glyph_picker}")

      # The pinned 1280x720 fixture puts the first result at (419, 245).
      # A matching query must draw a glyph there; an impossible query must
      # clear it. This catches a missing picker or broken search, not merely
      # a changed screenshot caused by focus/notifications. The initial
      # unfiltered grid is retained above for separate visual review.
      wtype("rocket-off")
      machine.sleep(1)
      search_result = picture("glyph-search", "395,220 50x50")
      result_colors = int(machine.succeed(
          "${lib.getExe pkgs.imagemagick} "
          f"{search_result} -format %k info:"
      ))
      assert result_colors > 20, f"glyph search did not render a result: {result_colors} colors"
      wtype("-M ctrl -k a -m ctrl no-such-hue-glyph-test-xyz")
      machine.sleep(1)
      empty_result = picture("glyph-no-match", "395,220 50x50")
      empty_colors = int(machine.succeed(
          "${lib.getExe pkgs.imagemagick} "
          f"{empty_result} -format %k info:"
      ))
      assert empty_colors <= 2, f"glyph search did not clear its result: {empty_colors} colors"

      # The next version comes while Noctalia runs: its service takes over at
      # once, alone, and names itself to Hydra.
      machine.succeed(
          "runuser -u ${testUser} -- sh -ec 'cd ${guestPluginRoot}; "
          "sed -i s/${version}/99.0.0/ catalog.toml hydra-update-examiner/plugin.toml; "
          "mv hydra-update-examiner/${serviceFile} hydra-update-examiner/service-99.0.0.luau; "
          "${lib.getExe pkgs.git} add -A; ${lib.getExe pkgs.git} commit -qm next'"
      )
      assert noctalia_msg("plugins update ${sourceName}").startswith("ok")
      wait_log("restarted service '${serviceId}' after source change")
      machine.sleep(2)
      machine.succeed("rm /tmp/hydra-requests")
      assert noctalia_msg(
          "plugin ${serviceId} all force-refresh"
      ).strip() == "ok: dispatched 1"
      machine.wait_until_succeeds("grep -F /evals /tmp/hydra-requests")
      machine.sleep(2)
      assert machine.succeed("grep -F /evals /tmp/hydra-requests | cut -d' ' -f2") == "hydra-update-examiner/99.0.0\n"

      # A new version whose service kept its file name: Noctalia keeps the old
      # one, and after four seconds the panel says so.
      assert noctalia_msg("panel-close").strip() == "ok"
      machine.succeed(
          "runuser -u ${testUser} -- sh -ec 'cd ${guestPluginRoot}; "
          "sed -i s/99.0.0/99.0.1/ catalog.toml hydra-update-examiner/plugin.toml; "
          "${lib.getExe pkgs.git} commit -qam unnamed'"
      )
      assert noctalia_msg("plugins update ${sourceName}").startswith("ok")
      machine.wait_until_succeeds("grep -F 99.0.1 ${materializedPluginRoot}/plugin.toml")
      machine.sleep(2)
      assert noctalia_msg("panel-open ${pluginId}:actions").strip() == "ok"
      machine.sleep(1)
      asking = picture("silent-soon", "0,50 1280x670")
      machine.sleep(6)
      machine.fail(f"cmp -s {asking} {picture('silent-later', '0,50 1280x670')}")
      assert noctalia_msg("panel-close").strip() == "ok"

      # Disabling the plugin while Hydra keeps it waiting ends quietly.
      asked = machine.succeed("wc -l < /tmp/hydra-requests").strip()
      machine.succeed("touch /tmp/hydra-slow")
      assert noctalia_msg(
          "plugin ${serviceId} all force-refresh"
      ).strip() == "ok: dispatched 1"
      machine.wait_until_succeeds(f"test $(wc -l < /tmp/hydra-requests) -gt {asked}")
      assert noctalia_msg("plugins disable ${pluginId}").strip() == "ok"
      wait_log("stopping service '${serviceId}' (no longer active)")
      machine.succeed("rm /tmp/hydra-slow")
      machine.sleep(1)

      logs = machine.succeed(journal)
      for forbidden in (
          "ignoring plugin '${pluginId}'",
          "[luau] ERR",
          "undeclared setting",
          "hot reload: failed",
      ):
          assert forbidden not in logs, f"unexpected log marker: {forbidden}"

      machine.succeed("systemctl stop noctalia-vm-session.service")
      machine.wait_until_fails("pgrep -x noctalia")
    '';
  }
)
