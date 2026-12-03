# SSH Key Setup for MAVEN HPC Operations

MAVEN requires SSH key-based authentication for non-interactive HPC data movement. Password-based authentication is not supported in CLI/MCP modes.

## Prerequisites

- SSH client installed (`ssh` command available)
- Access to HPC system
- Permissions to write to staging and campaign directories

## Step 1: Generate SSH Key Pair (if needed)

If you don't already have an SSH key:

```bash
ssh-keygen -t ed25519 -C "your_email@example.com"
```

When prompted:
- Save to default location: `~/.ssh/id_ed25519`
- Enter a passphrase (optional but recommended)

## Step 2: Copy Public Key to HPC

Copy your public key to the HPC system:

```bash
ssh-copy-id username@hpc-hostname
```

Or manually:

```bash
# On your local machine
cat ~/.ssh/id_ed25519.pub

# SSH to HPC and append to authorized_keys
ssh username@hpc-hostname
mkdir -p ~/.ssh
echo "paste-your-public-key-here" >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
chmod 700 ~/.ssh
```

## Step 3: Configure SSH Config File

Create or edit `~/.ssh/config`:

```ssh
# Example HPC configuration
Host my-hpc
    HostName actual-hpc-hostname.gov
    User your_username
    IdentityFile ~/.ssh/id_ed25519
    ServerAliveInterval 60
    ServerAliveCountMax 3
    
# For transfer nodes (if separate from login nodes)
Host my-hpc-transfer
    HostName transfer.hpc-hostname.gov
    User your_username
    IdentityFile ~/.ssh/id_ed25519
```

**Important:** The `Host` name (e.g., `my-hpc`) is what you'll use in MAVEN HPC configuration.

## Step 4: Test SSH Connection

Verify passwordless SSH works:

```bash
ssh my-hpc "echo 'Connection successful'"
```

If prompted for a password, SSH keys are not configured correctly.

## Step 5: Verify HPC Paths

Test access to your HPC directories:

```bash
# Test staging directory
ssh my-hpc "cd /path/to/staging && pwd"

# Test campaign directory
ssh my-hpc "cd /path/to/campaign && pwd"

# Test DIANA endpoint
ssh my-hpc "cd /path/to/diana/endpoint && pwd"
```

All commands should succeed without password prompts.

## Step 6: Configure MAVEN

Once SSH keys are working, configure MAVEN:

```bash
maven hpc setup <project_id> \
  --hpc-system my-hpc \
  --username your_username \
  --staging /path/to/staging \
  --campaign /path/to/campaign \
  --endpoint /path/to/diana/endpoint \
  --local-data /path/to/local/data
```

## Troubleshooting

### "Permission denied (publickey)"

- Verify public key is in `~/.ssh/authorized_keys` on HPC
- Check file permissions: `~/.ssh` (700), `~/.ssh/authorized_keys` (600)
- Ensure correct IdentityFile in `~/.ssh/config`

### "Connection refused"

- Verify HPC hostname is correct
- Check if you're using correct port (default: 22)
- Ensure HPC firewall allows SSH connections

### "Host key verification failed"

First-time connection to HPC:

```bash
ssh-keyscan my-hpc >> ~/.ssh/known_hosts
```

Or connect manually once to accept host key:

```bash
ssh my-hpc
```

### Still prompted for password

- SSH keys may not be enabled on HPC - contact HPC support
- Wrong username in `~/.ssh/config`
- Private key has wrong permissions: `chmod 600 ~/.ssh/id_ed25519`

## Security Best Practices

1. **Use a passphrase** for your SSH key (use `ssh-agent` to avoid repeated entry)
2. **Restrict key permissions**: `chmod 600 ~/.ssh/id_ed25519`
3. **Use separate keys** for different systems if needed
4. **Never share private keys** - only public keys (`.pub` files)
5. **Rotate keys periodically** (annually or per institutional policy)

## Windows (PuTTY) Users

If using PuTTY on Windows:

1. Generate key with PuTTYgen
2. Save private key as `.ppk` file
3. Copy public key to HPC `~/.ssh/authorized_keys`
4. In PuTTY session:
   - Connection → SSH → Auth → Private key file: browse to `.ppk`
   - Session → Save session with name (e.g., "my-hpc")
5. Configure MAVEN with `--using-ssh putty`

## Additional Resources

- [SSH Academy](https://www.ssh.com/academy/ssh/key)
- [GitHub SSH Guide](https://docs.github.com/en/authentication/connecting-to-github-with-ssh)
- Your HPC system's documentation for specific SSH policies
