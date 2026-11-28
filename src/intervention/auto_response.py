import ipaddress
import logging
import platform
import subprocess
import time
from src.config import PROJECT_ROOT

logger = logging.getLogger(__name__)

BLOCKLIST_FILE = PROJECT_ROOT / "data" / "blocklist.txt"


def _clean_field(value: str) -> str:
    """Make a free-text value safe for a one-line CSV record."""
    return str(value).replace("\r", " ").replace("\n", " ").replace(",", ";").strip()


def _strict_firewall_enabled() -> bool:
    """Honour the dashboard's 'strict firewall' toggle (defaults to on)."""
    try:
        from src.backend.db import get_setting
        return (get_setting("strict_firewall") or "true") == "true"
    except Exception:
        return True


class IPBlocker:
    def __init__(self):
        BLOCKLIST_FILE.parent.mkdir(parents=True, exist_ok=True)
        if not BLOCKLIST_FILE.exists():
            BLOCKLIST_FILE.touch()
        self.blocked_ips = set()
        self._load_blocklist()

    def _load_blocklist(self):
        try:
            with open(BLOCKLIST_FILE, "r") as f:
                for line in f:
                    if line.strip():
                        self.blocked_ips.add(line.split(",")[0].strip())
        except Exception as e:
            logger.error(f"Failed to load blocklist: {e}")

    def block_ip(self, ip_address: str, attack_type: str = "Unknown", confidence: str = "High") -> bool:
        """
        Adds the IP to the local blocklist.txt file and (optionally) the OS firewall.
        Returns True if newly blocked, False if already blocked or the IP is invalid.
        """
        # The IP can originate from API input, so it must be a real IP address
        # before it is written to disk or interpolated into any command.
        try:
            ip_address = str(ipaddress.ip_address(str(ip_address).strip()))
        except ValueError:
            logger.warning(f"[INTERVENTION] Refusing to block invalid IP: {ip_address!r}")
            return False

        if ip_address in self.blocked_ips:
            return False

        self.blocked_ips.add(ip_address)
        timestamp = int(time.time() * 1000)

        try:
            with open(BLOCKLIST_FILE, "a") as f:
                f.write(f"{ip_address},{_clean_field(attack_type)},{_clean_field(confidence)},{timestamp}\n")
            logger.info(f"[INTERVENTION] Blocked IP: {ip_address} (Reason: {attack_type})")
        except Exception as e:
            logger.error(f"Failed to write to blocklist: {e}")

        if platform.system() == "Windows" and _strict_firewall_enabled():
            try:
                cmd = (
                    f'New-NetFirewallRule -DisplayName "AegisNet Block {ip_address}" '
                    f'-Direction Inbound -Action Block -RemoteAddress {ip_address}'
                )
                subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                               capture_output=True, text=True, check=True, timeout=15)
                logger.info(f"[INTERVENTION] Windows Firewall rule added for IP: {ip_address}")
            except Exception:
                logger.warning("Failed to add firewall rule (requires admin)")

        return True

blocker = IPBlocker()
