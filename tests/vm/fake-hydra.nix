# Hydra and the channel server inside the guest, over HTTPS as Noctalia expects
# them. The newest evaluation is already published. Requests are logged to
# /tmp/hydra-requests; while /tmp/hydra-slow exists, none is answered.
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
    import http.server, os, ssl, time

    REVISION = "a" * 40
    ROW = f"""<tbody><tr><td><a class="row-link" href="https://hydra.nixos.org/eval/4242">4242</a></td>
    <td>nixpkgs <a onclick="copyToClipboard('{REVISION}', this)">aaaaaaaaaaaa</a></td>
    <td><span class="badge badge-success">1</span></td></tr></tbody>"""
    PAGES = {
        "channels.nixos.org/nixos-unstable/git-revision": REVISION,
        "hydra.nixos.org/jobset/nixos/unstable/evals": ROW,
    }


    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = self.headers["Host"] + self.path
            with open("/tmp/hydra-requests", "a") as log:
                print(url, self.headers["User-Agent"], file=log)
            while os.path.exists("/tmp/hydra-slow"):
                time.sleep(0.1)
            self.send_response(200 if url in PAGES else 404)
            self.end_headers()
            self.wfile.write(PAGES.get(url, "").encode())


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
