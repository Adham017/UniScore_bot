# Deploy to Oracle Cloud Always Free

Free tier: **4 ARM OCPU + 24 GB RAM**, enough for the bot **and** Ollama.

## Important before you start

- Oracle asks for a card for identity verification. If you stay inside the Always Free limits, there is no charge.
- Set a budget alert in the Oracle console to be safe.
- Choose **VM.Standard.A1.Flex** (ARM). Do not choose Intel/AMD shapes like `VM.Standard.E4.Flex`.
- ARM capacity can sometimes be unavailable (“Out of capacity”). Retry later, another region, or another availability domain.

## 1. Create the account

1. Go to <https://www.oracle.com/cloud/free/>.
2. Sign up and verify your email and card.
3. Log in to the Oracle Cloud console.

## 2. Generate an SSH key (on your computer)

```bash
ssh-keygen -t ed25519 -f ~/.ssh/oracle_arm -N ""
cat ~/.ssh/oracle_arm.pub
```

Copy the whole public key line.

## 3. Create the VM

In the Oracle console:

1. **Compute → Instances → Create instance**
2. Name: `telegram-assistant`
3. Image: **Canonical Ubuntu 24.04** (ARM64)
4. Shape: **VM.Standard.A1.Flex**
5. OCPU: `4`, Memory: `24 GB`
6. Paste your public SSH key
7. Make sure “Assign a public IPv4 address” is on
8. Create

Wait until the instance is **Running**, then copy its **Public IP**.

## 4. Open SSH port

In the instance → **Network security groups / Subnet → Ingress rules**:

- Allow TCP port `22` from `0.0.0.0/0`

You do **not** need to open port `11434` — Ollama stays local to the server.

## 5. Upload the project

On your computer:

```bash
cd "/home/mradham/Documents/Open Code/Telegram Assistant"
chmod +x deploy/*.sh
./deploy/upload_to_server.sh YOUR_PUBLIC_IP
```

This copies the code and `.env` but skips `.venv`, `data/` and caches.

Before uploading, fill these in your local `.env`:

```env
ALLOWED_USER_IDS=your_telegram_user_id
OWNER_ID=your_telegram_user_id
TIMEZONE=Asia/Tashkent
DEFAULT_CITY=Tashkent
```

`ALLOWED_USER_IDS` bo‘sh qolsa, bot hamma uchun ochiq bo‘ladi.

## 6. Set up the server

```bash
ssh -i ~/.ssh/oracle_arm ubuntu@YOUR_PUBLIC_IP
bash ~/telegram-assistant/deploy/setup_server.sh
```

The script:

- installs Python and dependencies,
- installs Ollama and pulls `llama3.2:3b`,
- sets `TIMEZONE=Asia/Tashkent`,
- sets `AI_BASE_URL=http://localhost:11434/v1`,
- clears `AI_API_KEY` (local model does not need it),
- creates and starts a `systemd` service.

## 7. Check it

```bash
sudo systemctl status telegram-assistant
journalctl -u telegram-assistant -f
```

You should see:

```text
Application started
```

Then test in Telegram:

```text
/start
/menu
/weather Tashkent
/dollar
/note server test
/notes
/remind 1m server test
/ai salom
/health
```

## Useful commands

```bash
# Restart bot
sudo systemctl restart telegram-assistant

# Stop bot
sudo systemctl stop telegram-assistant

# Logs
journalctl -u telegram-assistant -f

# Ollama status
sudo systemctl status ollama
ollama list
```

## If ARM capacity is unavailable

Oracle sometimes has no free ARM capacity. Options:

- retry a few times over the next hours/days,
- try a different region or availability domain,
- use the always-free AMD micro instance (small RAM — bot only, no Ollama).

## If you prefer cloud AI instead of Ollama

After setup, edit `.env` on the server:

```bash
nano ~/telegram-assistant/.env
```

Set:

```env
AI_BASE_URL=
AI_API_KEY=sk-your-openai-key
AI_MODEL=gpt-4o-mini
```

Then:

```bash
sudo systemctl restart telegram-assistant
```

No Ollama needed in that case.
