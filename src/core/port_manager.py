"""Local port ownership and typed firewall/service/process transaction plans."""

import socket
import uuid
import re

import psutil

from src.core.recovery.models import Operation, RecoveryError
from src.core.recovery.windows import WindowsBackend


class PortManager:
    def __init__(self, backend=None):
        self.backend = backend or WindowsBackend()

    @staticmethod
    def parse_ports(value):
        if isinstance(value, str):
            values = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, (list, tuple)):
            values = list(value)
        else:
            raise RecoveryError("Enter comma-separated port numbers")
        if not values or len(values) > 64:
            raise RecoveryError("Choose between 1 and 64 ports per transaction")
        ports = []
        for port in values:
            if isinstance(port, bool) or not re.fullmatch(r"[0-9]{1,5}", str(port)) or not 1 <= int(port) <= 65535:
                raise RecoveryError("Port numbers must be between 1 and 65535")
            ports.append(int(port))
        return sorted(set(ports))

    @staticmethod
    def listeners():
        rows = []
        processes = {}
        try:
            connections = psutil.net_connections(kind="inet")
        except psutil.AccessDenied as error:
            raise RecoveryError("Windows denied access to local port ownership. Elevate and refresh.") from error
        for connection in connections:
            if not connection.laddr or (connection.type == socket.SOCK_STREAM and connection.status != psutil.CONN_LISTEN):
                continue
            pid = connection.pid
            if pid not in processes:
                details = {"process": "Unavailable", "executable": "Unavailable", "started": None}
                if pid:
                    try:
                        process = psutil.Process(pid)
                        details = {"process": process.name(), "executable": process.exe(), "started": process.create_time()}
                    except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                        pass
                processes[pid] = details
            rows.append({"port": connection.laddr.port, "address": connection.laddr.ip,
                         "protocol": "TCP" if connection.type == socket.SOCK_STREAM else "UDP",
                         "pid": pid, **processes[pid]})
        return sorted(rows, key=lambda row: (row["port"], row["protocol"], row["address"]))

    def inventory(self):
        listeners = self.listeners()
        services = self.backend.ps("@(Get-CimInstance Win32_Service | Where-Object ProcessId -gt 0 | "
            "ForEach-Object {@{pid=[int]$_.ProcessId;name=$_.Name}}) | ConvertTo-Json -Compress")
        services = services if isinstance(services, list) else [services] if services else []
        for row in listeners:
            row["services"] = [service["name"] for service in services if service["pid"] == row["pid"]]
        rules = self.backend.ps("@(Get-NetFirewallRule -PolicyStore PersistentStore | "
            "Where-Object Name -like 'GhostyTools_Port_*' | ForEach-Object {"
            "$r=$_; $p=$r|Get-NetFirewallPortFilter;"
            "@{name=$r.Name;display=$r.DisplayName;direction=$r.Direction.ToString();action=$r.Action.ToString();"
            "enabled=$r.Enabled.ToString();protocol=[string]$p.Protocol;ports=@($p.LocalPort)}}) | ConvertTo-Json -Depth 5 -Compress")
        return {"listeners": listeners, "rules": rules if isinstance(rules, list) else [rules] if rules else []}

    @classmethod
    def firewall_operations(cls, ports, protocol="TCP", direction="Inbound", action="Block"):
        if protocol not in {"TCP", "UDP"} or direction not in {"Inbound", "Outbound"} or action not in {"Allow", "Block"}:
            raise RecoveryError("Choose TCP/UDP, inbound/outbound and allow/block")
        result = []
        for port in cls.parse_ports(ports):
            name = "GhostyTools_Port_" + uuid.uuid4().hex
            rule = {"DisplayName": f"Ghosty Tools {action} {protocol} {port} ({direction})",
                    "Description": "Created through Ghosty Tools SecurityRecoveryEngine; configuration rollback does not restore application sessions.",
                    "Enabled": "True", "Direction": direction, "Action": action, "Profile": "Any", "EdgeTraversalPolicy": "Block",
                    "Protocol": protocol, "LocalPort": [str(port)], "RemotePort": ["Any"],
                    "LocalAddress": ["Any"], "RemoteAddress": ["Any"], "Program": "Any", "Service": "Any"}
            result.append(Operation("port.firewall.v1", {"name": name, "port": port, "protocol": protocol, "direction": direction},
                                    {"exists": True, "rule": rule}, f"{action} {direction.lower()} {protocol} port {port}"))
        return result

    @staticmethod
    def removal_operations(rules):
        if not rules:
            raise RecoveryError("Select Ghosty-created firewall rules first")
        operations = []
        for rule in rules:
            if not isinstance(rule.get("name"), str) or not rule["name"].startswith("GhostyTools_Port_"):
                raise RecoveryError("Only selected Ghosty-created port rules can be removed here")
            operations.append(Operation("firewall.rule.v1", {"name": rule["name"]}, {"exists": False},
                                        "Remove port rule " + rule["display"]))
        return operations

    @staticmethod
    def service_operations(listeners, action):
        from src.core.services_manager import ServicesManager
        names = sorted({service for row in listeners for service in row.get("services", [])})
        return ServicesManager.operations(names, action)

    @staticmethod
    def process_operations(listeners):
        operations = {}
        for row in listeners:
            if not row.get("pid") or row.get("started") is None:
                raise RecoveryError("The selected process identity could not be established; refresh port ownership first")
            operations[row["pid"]] = Operation("process.stop.v1", {"pid": row["pid"], "started": row["started"]},
                {"running": False}, f"Terminate {row['process']} using port {row['port']}; unsaved data and connections cannot be recovered")
        if not operations:
            raise RecoveryError("Select listening ports first")
        return list(operations.values())
