# RHCSA EX200 local lab

This version serves the exam page through Nginx and runs submitted commands with Bash on the RHEL 9 VM. Command output and exit codes appear in the terminal panel. The review checks the actual VM configuration for each task.

## Deploy on RHEL 9 with Nginx

Copy or clone this repository to `/opt/rhcsa-exam` on the server. Install the required packages:

```bash
sudo dnf install -y python3 nginx httpd-tools openssl
```

Create a self-signed TLS certificate for the requested address and an Nginx login:

```bash
sudo install -d -m 700 /etc/pki/tls/private
sudo openssl req -x509 -nodes -newkey rsa:3072 -days 365 \
  -keyout /etc/pki/tls/private/rhcsa-lab.key \
  -out /etc/pki/tls/certs/rhcsa-lab.crt \
  -subj "/CN=10.10.10.11" \
  -addext "subjectAltName=IP:10.10.10.11"
sudo htpasswd -cB /etc/nginx/.htpasswd-rhcsa labuser
```

Choose a strong password when `htpasswd` prompts. Install the included Nginx and systemd configs, then start both services:

```bash
sudo cp /opt/rhcsa-exam/nginx-rhcsa.conf /etc/nginx/conf.d/rhcsa-lab.conf
sudo cp /opt/rhcsa-exam/rhcsa-lab.service /etc/systemd/system/rhcsa-lab.service
sudo nginx -t
sudo systemctl daemon-reload
sudo systemctl enable --now rhcsa-lab nginx
```

Allow HTTP (redirect only) and HTTPS through the host firewall:

```bash
sudo firewall-cmd --permanent --add-service=http
sudo firewall-cmd --permanent --add-service=https
sudo firewall-cmd --reload
```

Open `https://10.10.10.11` and sign in as `labuser` with the password you created. The self-signed certificate may prompt a browser trust warning. If another firewall or network ACL sits in front of this host, allow TCP 443 there too.

Nginx is the public-facing service. The Python command service remains bound to `127.0.0.1:8765`, behind Nginx authentication. It runs as root so RHCSA tasks can manage users, networking, storage, SELinux, and services. Submitted commands therefore have root privileges. Use a disposable practice VM or snapshot and restore it after the lab. Commands run in non-interactive Bash, so full-screen editors and interactive password prompts are unsupported; use non-interactive forms such as `printf 'user:password\n' | chpasswd`.

## Run `server.py` directly (without Nginx)

`server.py` can also serve the UI itself. Direct network mode requires HTTPS and HTTP Basic authentication. Make a root-only password file:

```bash
sudo install -d -o root -g root -m 700 /etc/rhcsa-lab
sudo install -o root -g root -m 600 /dev/null /etc/rhcsa-lab/password
sudoedit /etc/rhcsa-lab/password
```

Enter one strong password in the file, save, then start the direct HTTPS server on port 8443:

```bash
sudo python3 /opt/rhcsa-exam/server.py \
  --host 10.10.10.11 --port 8443 \
  --tls-cert /etc/pki/tls/certs/rhcsa-lab.crt \
  --tls-key /etc/pki/tls/private/rhcsa-lab.key \
  --auth-user labuser \
  --auth-password-file /etc/rhcsa-lab/password
```

Allow port 8443 through firewalld if it is enabled:

```bash
sudo firewall-cmd --permanent --add-port=8443/tcp
sudo firewall-cmd --reload
```

Open `https://10.10.10.11:8443` and sign in as `labuser`. The Python process must remain running. This direct mode does not use Nginx; use the Nginx setup above if you want the app at `https://10.10.10.11` without a port suffix. Do not run the direct mode on a network without TLS and authentication.
