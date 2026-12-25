"""Package the three AWS Lambda handlers and the Python AgentCore runtime."""
from pathlib import Path
import os
import zipfile


def add_file(archive, path, name):
    """Keep local permissions private and set predictable Lambda ZIP modes."""
    archive.write(path, name)
    info = archive.getinfo(str(name).replace(os.sep, "/"))
    executable = path.suffix == ".so" or str(name).replace(os.sep, "/").startswith("bin/")
    info.create_system = 3
    info.external_attr = (0o100755 if executable else 0o100644) << 16


build=Path('build')
build.mkdir(exist_ok=True)
for component,extra in {
    'tools':{'data_tools.py':'data/data_tools.py'},
    'portal':{}, 'dispatch':{},
    'agent':{'grounding.py':'knowledge/grounding.py','gateway_client.py':'gateway/client.py'}
}.items():
    if not Path('src',component+'.py').exists():
        continue
    with zipfile.ZipFile(build/(component+'.zip'),'w',zipfile.ZIP_DEFLATED) as z:
        for name,path in {**extra,component+'.py':'src/'+component+'.py','common.py':'src/common.py'}.items():
            add_file(z, Path(path), name)
        if component in ('agent','tools','dispatch'):
            source=Path(os.environ.get("AGENT_DEPS","build/agent-deps"))
            assert (source/'boto3').exists() and (source/'bedrock_agentcore').exists()
            for f in sorted(source.rglob('*')):
                if f.is_file() and '__pycache__' not in f.parts:
                    rel=f.relative_to(source)
                    if rel.parts[0:2]==('botocore','data') and len(rel.parts)>3 and rel.parts[2] not in (
                       's3','sso','sso-oidc','sts','dynamodb','dynamodbstreams','glue','context','athena',
                       'bedrock-agentcore','bedrock-agentcore-control','bedrock-runtime','bedrock-agent-runtime','signin','s3control','s3tables','s3vectors','cloudwatch','logs','xray','iam','lambda','ec2','cognito-idp','bedrock'):
                        continue
                    add_file(z, f, rel)
    print(component,(build/(component+'.zip')).stat().st_size)
