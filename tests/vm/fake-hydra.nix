# Hydra and the channel server inside the guest, over HTTPS as Noctalia expects
# them. The newest evaluation is already published, and newer than the installed
# version; while /tmp/hydra-building exists there is one more, with one of ten
# blockers left. Requests are logged to /tmp/hydra-requests; while
# /tmp/hydra-slow exists, none is answered.
{ pkgs, ... }:
let
  names = [
    "hydra.nixos.org"
    "channels.nixos.org"
  ];
  certificates = pkgs.runCommand "fake-hydra-certificates" { nativeBuildInputs = [ pkgs.minica ]; } ''
    minica --ca-cert ca.pem --ca-key ca.key --domains ${pkgs.lib.concatStringsSep "," names}
    install -Dm644 -t $out ca.pem */cert.pem */key.pem
  '';
  server = pkgs.writeText "fake-hydra.py" ''
    import http.server, json, os, ssl, time

    PUBLISHED = "a" * 40


    def row(number, revision, queued):
        return f"""<tr><td><a class="row-link" href="https://hydra.nixos.org/eval/{number}">{number}</a></td>
        <td><time data-timestamp="{1797000000 + number}">today</time></td>
        <td>nixpkgs <a onclick="copyToClipboard('{revision}', this)">{revision[:12]}</a></td>
        <td><span class="badge badge-success">20</span></td>
        <td><span class="badge badge-secondary">{queued}</span></td></tr>"""


    def page(url):
        building = os.path.exists("/tmp/hydra-building")
        passed = {"job": "nixos.tests.login.x86_64-linux", "finished": 1, "buildstatus": 0}
        return {
            "channels.nixos.org/nixos-unstable/git-revision": PUBLISHED,
            "hydra.nixos.org/jobset/nixos/unstable/evals": "<tbody>"
            + (row(4343, "b" * 40, 6) if building else "")
            + row(4242, PUBLISHED, "")
            + "</tbody>",
            "hydra.nixos.org/eval/4343/job/tested": json.dumps({"id": 7, "finished": 0}),
            "hydra.nixos.org/build/7/constituents": json.dumps(
                [passed | {"id": number} for number in range(10, 19)]
                + [{"id": 19, "job": "nixos.tests.openssh.x86_64-linux", "finished": 0}]
            ),
        }.get(url)


    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = self.headers["Host"] + self.path
            with open("/tmp/hydra-requests", "a") as log:
                print(url, self.headers["User-Agent"], file=log)
            while os.path.exists("/tmp/hydra-slow"):
                time.sleep(0.1)
            body = page(url)
            answer = (body or "").encode()
            self.send_response(404 if body is None else 200)
            self.send_header("Content-Length", str(len(answer)))
            self.end_headers()
            self.wfile.write(answer)


    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain("${certificates}/cert.pem", "${certificates}/key.pem")
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 443), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
  '';
in
{
  networking.hosts."127.0.0.1" = names;
  security.pki.certificateFiles = [ "${certificates}/ca.pem" ];
  systemd.services.fake-hydra = {
    wantedBy = [ "multi-user.target" ];
    serviceConfig.ExecStart = "${pkgs.lib.getExe pkgs.python3} ${server}";
  };
}
