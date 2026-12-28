#!/usr/bin/env python3
"""Build a runtime-only ZIP from an explicit allowlist; never copy local settings."""
import argparse
import ast
import hashlib
from pathlib import Path
import re
import zipfile

ROOT = Path(__file__).resolve().parents[1]
FIXED = (
    'backend/__init__.py', 'backend/wsgi.py', 'backend/reminder_worker.py',
    'backend/collection_worker.py', 'backend/requirements.txt',
    'scripts/check-environment.py', 'scripts/start-production.sh',
    'scripts/start-background.sh', 'scripts/run-with-reminders.sh',
    'docs/environment.md',
)
STATIC_SUFFIXES = {'.html', '.js', '.css', '.svg', '.ico', '.png', '.jpg', '.jpeg', '.webp', '.woff', '.woff2', '.ttf'}
SENSITIVE_PATTERNS = {
    'mobile_number': r'(?<!\d)1[3-9][0-9]{9}(?!\d)',
    'masked_mobile_number': r'(?<!\d)1[3-9]\d[*xX]{3,6}\d{4}(?!\d)',
    'landline_number': r'(?<!\d)0\d{2,3}[- ]\d{7,8}(?!\d)',
    'identity_number': r'(?<![0-9A-Za-z])\d{6}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[0-9Xx](?![0-9A-Za-z])',
    'email_address': r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}',
    'private_ipv4': r'(?<![\d.])(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3})(?![\d.])',
    'private_key': r'-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----',
    'credential_literal': r'''(?i)(?:api[_-]?key|password|access[_-]?token|client[_-]?secret)\s*[:=]\s*["']([^"']+)["']''',
    'credential_in_url': r'https?://[^\s/]+:[^\s/]+@',
}


def scan(files):
    findings = []
    for name, content in sorted(files.items()):
        try:
            text = content.decode('utf-8')
        except UnicodeDecodeError:
            continue
        for category, pattern in SENSITIVE_PATTERNS.items():
            for match in re.finditer(pattern, text):
                line = text.count('\n', 0, match.start()) + 1
                findings.append('{}:{} {}'.format(name, line, category))
    if findings:
        # Report locations only, never the matched private values.
        raise ValueError('Sensitive-content review required:\n' + '\n'.join(findings))


def collect_files():
    mapping = {name: ROOT / name for name in FIXED}
    for path in (ROOT / 'backend/app').rglob('*.py'):
        if path.name.startswith('test_') or any(part in ('tests', 'fixtures') for part in path.parts):
            raise ValueError('Unexpected test file inside application: ' + str(path.relative_to(ROOT)))
        mapping[path.relative_to(ROOT).as_posix()] = path
    if not (ROOT / 'web/dist/index.html').is_file():
        raise ValueError('Build web/dist before packaging')
    for path in (ROOT / 'web/dist').rglob('*'):
        if path.is_file():
            if path.suffix not in STATIC_SUFFIXES:
                raise ValueError('Unexpected frontend build file: ' + str(path.relative_to(ROOT)))
            mapping[path.relative_to(ROOT).as_posix()] = path
    mapping['README.md'] = ROOT / 'docs/production-package.md'
    for name in ('site_config', 'site_adapters'):
        mapping['backend/' + name + '.py'] = ROOT / 'backend' / (name + '.example.py')
    for name, path in mapping.items():
        if not path.is_file() or path.is_symlink() or ROOT not in path.resolve().parents:
            raise ValueError('Missing or unexpected source: ' + name)
    files = {name: path.read_bytes() for name, path in mapping.items()}
    config = {}
    for node in ast.parse(files['backend/site_config.py'].decode('utf-8')).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            config[node.targets[0].id] = ast.literal_eval(node.value)
    if config.get('RUN_MODE') != 'production' or config.get('AI_ASSISTANT_ENABLED') is not False:
        raise ValueError('Production template must disable unconfigured AI')
    for name in ('HELP_URL', 'FEEDBACK_URL', 'AI_ASSISTANT_URL', 'AI_ASSISTANT_API_KEY',
                 'DUTY_URL', 'ROBOT_URL', 'ROBOT_GROUP_ID'):
        if config.get(name) != '':
            raise ValueError('Deployment value must be blank in template: ' + name)
    return files


def collector_templates(directory):
    # Only accept the three sanitized sources. Never bundle the site's edited copies.
    expected = {
        'alt_sso_login.py': ('SSO_LOGIN_URL', 'SSO_PROXY_URL', 'SSO_REDIRECT_URL', 'SSO_LOGIN_PAYLOAD'),
        'query_alerts.py': ('ALERT_QUERY_URL', 'ALERT_GROUP_A_JQL', 'ALERT_GROUP_B_JQL'),
        'query_event.py': ('EVENT_QUERY_URL', 'EVENT_GROUP_A_JQL', 'EVENT_GROUP_B_JQL'),
    }
    files = {}
    for name, fields in expected.items():
        path = directory / name
        if not path.is_file() or path.is_symlink():
            raise ValueError('Missing or unexpected collector template: ' + name)
        content = path.read_bytes()
        assignments = {
            node.targets[0].id: node.value for node in ast.parse(content, filename=name).body
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
        }
        for field in fields:
            if field not in assignments:
                raise ValueError('Missing template field: ' + field)
            value = ast.literal_eval(assignments[field])
            if field == 'SSO_LOGIN_PAYLOAD':
                if not isinstance(value, dict) or set(value) != {'loginName', 'password', 'req', 'systemId'}:
                    raise ValueError('Unexpected SSO payload fields in template')
                values = value.values()
            else:
                values = [value]
            if not all(isinstance(v, str) and re.fullmatch(r'<填写[^<>\r\n]+>', v) for v in values):
                raise ValueError('Collector template requires a placeholder: ' + field)
        files['optional/site_collectors/' + name] = content
    return files


def build(output, templates=None):
    output = output.resolve()
    checksum = output.with_name(output.name + '.sha256')
    if output.suffix != '.zip' or output.exists() or checksum.exists():
        raise ValueError('Choose a new .zip output path; existing deliveries are not overwritten')
    files = collect_files()
    if templates is not None:
        files.update(collector_templates(templates))
    scan(files)
    files['MANIFEST.sha256'] = ''.join(
        '{}  {}\n'.format(hashlib.sha256(content).hexdigest(), name)
        for name, content in sorted(files.items())).encode('utf-8')
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(str(output), 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name, content in sorted(files.items()):
            info = zipfile.ZipInfo('OPS-Flask-Python3.7/' + name)
            info.create_system = 3
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if name.startswith('scripts/') and name.endswith('.sh') else 0o644
            info.external_attr = (0o100000 | mode) << 16
            archive.writestr(info, content)
    with zipfile.ZipFile(str(output)) as archive:
        if archive.testzip() is not None or len(archive.infolist()) != len(files):
            raise ValueError('Archive integrity check failed')
        for name, content in files.items():
            if archive.read('OPS-Flask-Python3.7/' + name) != content:
                raise ValueError('Archive content mismatch: ' + name)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    checksum.write_text('{}  {}\n'.format(digest, output.name), encoding='utf-8')
    print('Production ZIP: {} files, {} bytes'.format(len(files), output.stat().st_size))
    print('Sensitive-pattern scan: 0 findings; local configuration was excluded')
    print('SHA-256: ' + digest)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path, help='New production ZIP path')
    parser.add_argument('--collector-templates', type=Path, help='Directory containing the three sanitized collector templates')
    args = parser.parse_args()
    try:
        build(args.output, args.collector_templates)
    except (ValueError, OSError) as error:
        parser.exit(1, str(error) + '\n')
