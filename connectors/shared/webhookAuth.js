const crypto = require('crypto');

/**
 * Constant-time string comparison (hash both sides first so lengths match).
 */
function secretMatches(provided, expected) {
  if (!provided || !expected) return false;
  const a = crypto.createHash('sha256').update(String(provided)).digest();
  const b = crypto.createHash('sha256').update(String(expected)).digest();
  return crypto.timingSafeEqual(a, b);
}

/**
 * Express middleware that requires a shared secret on an inbound webhook.
 *
 * These webhooks can trigger dumb-phone commands (reply to contacts, read the
 * Vault, call Claude), and the sender number is just a field in the payload —
 * anyone who can reach the port could forge it. So the secret is mandatory:
 * if `envVar` is unset, the webhook is disabled (503) rather than left open.
 *
 * The secret is accepted from the `X-Webhook-Secret` header or `?secret=`.
 */
function requireWebhookSecret(name, envVar) {
  const secret = (process.env[envVar] || '').trim();
  if (!secret) {
    console.warn(
      `[${name}] ${envVar} not set — webhook DISABLED (all calls rejected). ` +
      `Generate one with \`openssl rand -hex 32\`, put it in .env, and append ?secret=<value> to the webhook URL.`
    );
  }
  return (req, res, next) => {
    if (!secret) return res.status(503).json({ error: `${envVar} not configured` });
    const provided = req.get('x-webhook-secret') || req.query.secret || '';
    if (!secretMatches(provided, secret)) return res.status(403).json({ error: 'invalid secret' });
    return next();
  };
}

module.exports = { requireWebhookSecret, secretMatches };
