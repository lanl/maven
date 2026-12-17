import sys
import shutil
import subprocess
import re

def lanl_kerberos_check():
    """Return an error message, or None if the ticket is valid or the platform is not darwin/linux."""
    if sys.platform in {"darwin", "linux"}:
        klist_path = shutil.which("/usr/bin/klist")
        if klist_path is None:
            return "LANL Kerberos is required to access HPC"

        result = subprocess.run([klist_path], capture_output=True, text=True, check=False)

        output = f"{result.stdout}\n{result.stderr}"

        principal_line = next((line for line in output.splitlines() if re.match(r"^\s*(default\s+)?principal\s*:", line, re.IGNORECASE)), None)

        if principal_line is None:
            if sys.platform == "linux":
                return "No LANL Kerberos ticket found. In a new terminal run 'kinit' to create one and then try again here."
            else:
                return "No LANL Kerberos ticket found. Create one and try again."

        match = re.search(r"principal:\s*(.+)$", principal_line, re.IGNORECASE)
        if match is None:
            if sys.platform == "linux":
                return "LANL Kerberos check was invalid. In a new terminal, run 'kdestroy' and 'kinit'. After, try again here."
            else:
                return "LANL Kerberos ticket was invalid. Close existing ticket, recreate one, and try again here."

        principal = match.group(1).strip()

        username, separator, realm = principal.partition("@")

        if not separator or not username or not realm:
            if sys.platform == "linux":
                return "Invalid LANL Kerberos ticket; must resemble 'user@lanl.gov'. In a new terminal, run 'kdestroy' and 'kinit'. After, try again here."
            else:
                return "Invalid LANL Kerberos ticket; must resemble 'user@lanl.gov'. Change existing ticket and try again."

        if username.isnumeric():
            return f"Select the LANL Kerberos ticket with an alphabetical username not '{username}'"

        if any(char.isdigit() for char in realm) or not realm.lower().endswith("lanl.gov"):
            if sys.platform == "linux":
                return "Invalid LANL Kerberos ticket; must end with 'lanl.gov'. In a new terminal, run 'kdestroy' and 'kinit'. After, try again here."
            else:
                return "Invalid LANL Kerberos ticket; must end with 'lanl.gov'. Change existing ticket and try again."
