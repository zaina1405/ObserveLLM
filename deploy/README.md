# Put the Fishbowl online

Works on a fresh Ubuntu machine, including Oracle's free Arm one.

**1. Reserve the address.** In the Oracle console, give the machine a *reserved* public IP, so its address survives a restart.

**2. Open the cloud firewall.** Oracle console → your instance → its subnet → security list → add two ingress rules: source `0.0.0.0/0`, protocol TCP, destination ports `80` and `443`. The setup script opens the machine's own firewall, but it can't open this one.

**3. Copy the project up** from PowerShell on your computer, in the folder that has `ai-sandbox-pet.tar.gz`:

```powershell
scp -i path\to\your-key.key ai-sandbox-pet.tar.gz ubuntu@YOUR_IP:
ssh -i path\to\your-key.key ubuntu@YOUR_IP
```

**4. Run the setup** on the server:

```bash
tar xzf ai-sandbox-pet.tar.gz
./ai-sandbox-pet/deploy/setup.sh                    # address: https://YOUR-IP.sslip.io
./ai-sandbox-pet/deploy/setup.sh pet.example.com    # or your own domain, once its A record points here
```

It asks for your Claude API key without showing it. The key goes into `deploy/.env` on the server and nowhere else. Press Enter to skip it and run on free instinct.

To update later, copy a new archive up, unpack it over the old folder and run the script again. It keeps your settings and the world.

## Backups

A backup runs every night at 09:00 UTC. The last 7 stay on the server, which does not help if the server itself goes away, and Oracle can reclaim free machines that sit idle. To send a copy off the machine:

1. Create a private Object Storage bucket in the Oracle console.
2. In it, create a pre-authenticated request for the *bucket*, with access "Permit object writes" and a far expiry date.
3. Add the URL to `deploy/.env` as `BACKUP_PUT_URL=https://...` and run `setup.sh` again. Treat the URL like a password.

Better still, make the bucket belong to a different account or provider, so losing the Oracle account doesn't lose both.

All commands below run in the `deploy` folder.

```bash
sudo docker compose exec -T app python -m app.backup       # back up now

# restore: put FILE.gz in the current folder first
sudo docker compose stop app
sudo docker compose run --rm -T -v "$PWD:/restore:ro" app python -m app.backup --restore /restore/FILE.gz
sudo docker compose start app
```

## Everyday commands

```bash
sudo docker compose logs -f app        # watch it think
sudo docker compose ps                 # is it running?
nano .env && sudo docker compose up -d # change a setting (for example the daily budget)
grep ADMIN_TOKEN .env                  # the password for the admin API

# research data, one file per table
sudo docker compose exec -T app python -m app.export /data/export
sudo docker compose cp app:/data/export ./export
```
