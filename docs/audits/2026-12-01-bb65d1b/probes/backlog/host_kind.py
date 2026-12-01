"""Read-only prerequisites for target-only claims. No power, ACL or device changes."""
import os,shutil,subprocess,json,platform
from pathlib import Path
def tool(*args):
    cmd=subprocess.run(args,check=False,text=True,capture_output=True,timeout=8)
    return cmd.stdout.strip() if cmd.returncode==0 else None
dist=platform.freedesktop_os_release()
print(json.dumps({'os':dist['PRETTY_NAME'],'machine':platform.machine(), 'dedicated_target_authorized':False, 'systemd_booted':Path('/run/systemd/system').is_dir(), 'detected_nvidia_device_nodes':len(list(Path('/dev').glob('nvidia[0-9]*'))), 'nvidia_smi_available':bool(shutil.which('nvidia-smi')),'compose':tool('docker','compose','version','--short'),'engine':tool('docker','version','--format','{{.Server.Version}}'),'cgroup_limits':tool('docker','info','--format','{{.CgroupVersion}}/{{.CgroupDriver}} memory={{.MemoryLimit}} cpu={{.CpuCfsQuota}} pids={{.PidsLimit}}'),'reboot_performed':False,'gpu_inference_performed':False}))
