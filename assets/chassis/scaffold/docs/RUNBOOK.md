# {{slug}} — Install & Run

Operator guide. It does not contain the intended solution or a flag value.

## 1. Prerequisites

Docker (`docker run --rm hello-world` works) and the factory checkout this lab was generated in.
The lab starts FROM the pre-built chassis image; build it once per machine:

```bash
python3 scripts/chassis.py ensure
```

## 2. Run it (recommended)

```bash
scripts/run-lab.sh "{{lab_path}}"            # local only
scripts/run-lab.sh "{{lab_path}}" --tunnel   # plus a Cloudflare quick tunnel
```

`run-lab.sh` builds the image, mints a fresh flag for the session, starts the container on a
free 127.0.0.1 port and prints the URL. The factory console lists it under **Running labs**,
where **Stop** closes the tunnel and removes the container.

## 3. Run it by hand

```bash
docker build -t {{slug}} "{{lab_path}}"
export LAB_FLAG="$(python3 -c "import secrets;print('FLAG{'+secrets.token_urlsafe(24)+'}')")"
docker run -d --rm --name {{slug}} -p 127.0.0.1:3000:3000 -e LAB_FLAG="$LAB_FLAG" {{slug}}
```

Open http://localhost:3000, create a workspace, and start exploring. The app refuses to start if
the flag has the wrong shape, and mints a random one if `LAB_FLAG` is unset. The startup log
prints a short SHA-256 prefix of the live flag.

Behind an HTTPS proxy, add `-e COOKIE_SECURE=1 -e TRUST_PROXY=1`.

## 4. Stop and reset

- Stop: `docker rm -f {{slug}}`, or **Stop** in the console.
- Reset: run it again. Nothing is persisted, so every start is a clean slate.

## 5. Troubleshooting

| Symptom | Fix |
|---|---|
| `pull access denied for {{chassis_name}}` | Run `python3 scripts/chassis.py ensure` first |
| `port is already allocated` | Map another host port: `-p 127.0.0.1:8080:3000` |
| Container exits at once with a LAB_FLAG message | The flag has the wrong shape; mint one as in step 3 |
| Players see "Too many requests" | Sign-in and sign-up allow 40 requests per minute per IP; wait a minute |
