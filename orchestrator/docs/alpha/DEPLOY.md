# Single-server deployment

One server (for example 4 vCPU, 16 GB RAM, 200 GB disk) running Ubuntu 24.04 holds both the control plane
and the runner. Nothing new is added to the architecture: they talk over loopback.

**Read first.** The design assumes the runner has its own machine. On one server the separation is only
logical: the runner user is in the `docker` group, which is equivalent to root, so a runner or Docker escape
reaches the control plane. `orch runner-check` will report `dedicated host: FAIL` because the control
plane's containers share the daemon. That is correct. Do not edit the check. Accept the exception in writing
for this alpha, or use two hosts (below). On a shared server, generate applications only: do not run lab
verification or research experiments there.

Confirm first that your hosting provider's terms allow building security-testing software on the server.

## 1. Prepare the server
Allow inbound SSH only. Install Docker Engine 28 or later with the Compose plugin from
[Docker's apt repository](https://docs.docker.com/engine/install/ubuntu/), then:

    sudo apt-get install -y git openssl python3
    sudo adduser factory && sudo usermod -aG docker factory          # control plane operator
    sudo useradd -r -m -d /var/lib/orch-runner orch-runner && sudo usermod -aG docker orch-runner

## 2. Backup key (on your workstation, not the server)
    openssl req -x509 -newkey rsa:3072 -days 1825 -subj /CN=factory-backup -keyout backup-key.pem -out backup-cert.pem
    scp backup-cert.pem factory@<server>:
Keep `backup-key.pem` and its passphrase safe. Without them backups cannot be read.

## 3. Control plane (as `factory`)
    git clone -b release/v0.1.0-alpha https://github.com/404Yeti/vulnerable-website-factory.git ~/source
    mkdir -p ~/factory-orchestrator/config && cp ~/backup-cert.pem ~/factory-orchestrator/config/
    ~/source/orchestrator/deploy/bundle.sh                           # prints dist/factory-orchestrator-<V>.tar.gz
    cd ~/source/orchestrator/dist && sha256sum -c factory-orchestrator-<V>.tar.gz.sha256
    tar -xzf factory-orchestrator-<V>.tar.gz && ./factory-orchestrator-<V>/deploy/install.sh
    cd ~/factory-orchestrator
    releases/<V>/deploy/ctl.sh setup user add admin --role admin     # password of 12 or more
    releases/<V>/deploy/switch.sh <V>
    current/deploy/ctl.sh validate
    current/deploy/ctl.sh cli runner add exec-1                      # prints the runner token once

Console, from your workstation: `ssh -N -L 8443:127.0.0.1:8443 factory@<server>`, then
https://localhost:8443. The certificate is self-signed: compare its fingerprint once.

## 4. Runner (as an administrator)
    sudo git clone -b release/v0.1.0-alpha https://github.com/404Yeti/vulnerable-website-factory.git /opt/factory
    sudo chown -R orch-runner: /opt/factory
    sudo ln -s /opt/factory/orchestrator /opt/factory-orchestrator
Build what the quality gate needs, from a checkout made under umask 022. These are the only steps that use the
network.

    cd /opt/factory
    sudo -u orch-runner python3 scripts/chassis.py ensure
    sudo docker build -t orch-verify-tester:1 -f - . <<'DOCKER'
    FROM python:3.12-slim-bookworm
    COPY requirements-test.txt /tmp/
    ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
    RUN apt-get update && apt-get install -y --no-install-recommends libatomic1 && rm -rf /var/lib/apt/lists/*
    RUN pip install --no-cache-dir -r /tmp/requirements-test.txt \
     && playwright install --with-deps chromium && chmod -R a+rX /ms-playwright
    DOCKER
    sudo docker run --rm --user "$(id -u orch-runner):$(id -g orch-runner)" --cap-drop ALL \
      --security-opt no-new-privileges -e HOME=/tmp -v /opt/factory/tests/ui:/w -w /w \
      node:20-bookworm-slim npm ci --ignore-scripts --no-audit --no-fund
    sudo docker pull python:3.12-slim
    sudo -u orch-runner git -C /opt/factory status --porcelain       # prints nothing
    sudo -u orch-runner git -C /opt/factory rev-parse HEAD           # the commit to pin
    sudo docker image inspect -f '{{.Id}}' orch-verify-tester:1      # tester_image

Configure:

    sudo install -d -m 755 /etc/orch-runner
    sudo install -m 600 -o orch-runner /dev/null /etc/orch-runner/token     # then paste the token into it
    sudo install -m 644 /home/factory/factory-orchestrator/config/tls/cert.pem /etc/orch-runner/ca.pem

`/etc/orch-runner/runner.json`:

    {
      "name": "exec-1",
      "server": "https://127.0.0.1:8443",
      "ca_file": "/etc/orch-runner/ca.pem",
      "token_file": "/etc/orch-runner/token",
      "workdir": "/var/lib/orch-runner",
      "verifier": {"path": "/opt/factory", "commit": "<HEAD>"},
      "evaluation": {"path": "/opt/factory/evaluation", "commit": "<HEAD>"},
      "tester_image": "<sha256:...>",
      "lab_execution": true,
      "artifacts": {},
      "limits": {"memory_mb": 512, "cpus": 1, "pids": 128, "read_only": true}
    }

Check, then start. Every check except `dedicated host` must pass.

    cd /opt/factory-orchestrator
    sudo -u orch-runner python3 -m orch runner-check /etc/orch-runner/runner.json
    sudo cp deploy/runner/orch-runner.service /etc/systemd/system/
    sudo systemctl daemon-reload && sudo systemctl enable --now orch-runner
    journalctl -u orch-runner -f

The `orch-tunnel.service` unit is not used on one server.

## 5. Acceptance test
As `factory`, in `~/factory-orchestrator`:

    current/deploy/ctl.sh cli start first-app --kind compose --runner exec-1
    current/deploy/ctl.sh cli production        # repeat until first-app leaves "generating"
    current/deploy/ctl.sh cli start second-app --kind compose --runner exec-1

The first is the banking application, the second a generic one. Acceptance: at least one shows `candidate`
and `Quality verified`. Then enable the schedule as in the [Operator guide](OPERATOR.md).

## Two hosts instead
Keep the control plane on one host and run section 4 on a dedicated VM, adding
`deploy/runner/orch-tunnel.service` with an `orch-control` host entry in the runner user's SSH config and a
key on the control plane restricted to
`restrict,port-forwarding,permitopen="127.0.0.1:8443",command="/bin/false"`. All checks then pass.

## Upgrade and rollback
Before an upgrade:
1. No unfinished jobs, and the schedule disabled.
2. `ctl.sh backup`, then `ctl.sh restore --check` on that backup from your workstation. Copy it off the server.
3. Note `readlink current` (the release to return to).
4. On the execution host, stop the runner and tag the image you are about to replace:
   `docker tag vwf-chassis:2 vwf-chassis:2-previous`.

Upgrade: build and `install.sh` the new bundle, `releases/<V>/deploy/switch.sh <V>`, then `status` and
`cli audit verify`. On the execution host check out the new commit in a **separate** directory with umask 022, run
`chassis.py ensure`, pin that path and commit in a copy of `runner.json`, and run `runner-check`.

Rollback: `cli emergency-stop`, `releases/<previous>/deploy/switch.sh <previous>`, then on the execution host
retag `vwf-chassis:2-previous` as `vwf-chassis:2` and start the runner with the old configuration. The database
changes in this release only add to it; returning to the first alpha snapshot has not been tested. Restore a
backup only if `audit verify` fails, and note that a restore discards records made after it.
