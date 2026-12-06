"""Bearer authentication and Job access policy, independent of HTTP routing."""
import hashlib
import json
import os
import re

TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{32,128}')


class BearerAuth:
    def __init__(self, tokens=None):
        if tokens is None:
            tokens = json.loads(os.environ.get('POSTCARD_API_TOKENS', '{}'))
        if not isinstance(tokens, dict) or any(
            not isinstance(token, str) or not TOKEN_PATTERN.fullmatch(token)
            or not isinstance(owner, str) or not owner.strip() or len(owner) > 128
            for token, owner in tokens.items()
        ):
            raise ValueError('Expected a mapping of 32-128 character bearer tokens to owner ids')
        # Retain only SHA-256 digests of high-entropy API tokens, not raw secrets.
        self._owners = {hashlib.sha256(token.encode('ascii')).digest(): owner
                        for token, owner in tokens.items()}

    def authenticate(self, headers):
        values = headers.get_all('Authorization', [])
        if len(values) != 1:
            return None
        parts = values[0].split()
        if len(parts) != 2 or parts[0].lower() != 'bearer':
            return None
        token = parts[1]
        if not TOKEN_PATTERN.fullmatch(token):
            return None
        return self._owners.get(hashlib.sha256(token.encode('ascii')).digest())


def require_owner(job, owner_id):
    """Hide both legacy ownerless Jobs and foreign Jobs as missing."""
    if not owner_id or job.owner_id != owner_id:
        raise KeyError(job.id)


def scoped_key(owner_id, key):
    """Separate idempotency namespaces without storing the client credential."""
    return hashlib.sha256(json.dumps([owner_id, key], ensure_ascii=False).encode()).hexdigest()
