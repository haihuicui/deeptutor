"""SSH helper for DeepTutor deployment. Usage:
  python scripts/_ssh.py exec "<command>" [timeout]
  python scripts/_ssh.py upload <local> <remote>
  python scripts/_ssh.py download <remote> <local>
"""
import sys, os
os.environ.pop("MSYS2_ARG_CONV_EXCL", None)
import paramiko

HOST = "202.182.118.153"
USER = "root"
PASS = os.environ.get("DEEPTUTOR_SSH_PASS", "")

def client():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, username=USER, password=PASS, timeout=20, banner_timeout=20)
    return c

def main():
    mode = sys.argv[1]
    c = client()
    if mode == "exec":
        cmd = sys.argv[2]
        timeout = int(sys.argv[3]) if len(sys.argv) > 3 else 120
        stdin, stdout, stderr = c.exec_command(cmd, timeout=timeout)
        out = stdout.read().decode("utf-8", "replace")
        err = stderr.read().decode("utf-8", "replace")
        code = stdout.channel.recv_exit_status()
        print(out)
        if err.strip():
            print("--- STDERR ---")
            print(err)
        print(f"--- EXIT {code} ---")
    elif mode == "upload":
        local, remote = sys.argv[2], sys.argv[3]
        sftp = c.open_sftp()
        print(f"uploading {local} -> {remote} ...")
        sftp.put(local, remote)
        sftp.close()
        print("done")
    elif mode == "download":
        remote, local = sys.argv[2], sys.argv[3]
        sftp = c.open_sftp()
        sftp.get(remote, local)
        sftp.close()
        print("done")
    c.close()

if __name__ == "__main__":
    main()
