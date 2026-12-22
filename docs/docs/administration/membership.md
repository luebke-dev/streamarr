---
description: Connect Streamarr membership packages to groups, check payment configuration and issue individual or batch vouchers.
---

# Packages and vouchers

Memberships are optional. Enable **Administration → Settings → General → Subscriptions** to show the membership pages. Normal library and permission checks still apply with subscriptions off.

A **group** defines access. A **package** links a plan to that group. A **voucher** grants membership for a fixed number of days. This server feature is separate from [Streamarr Link](link.md).

## Configure a package

1. Create a [group](user-management.md#permissions) with the intended library, playback and download limits.
2. Open **Subscription Packages → Create Package**. Check the payment provider status before entering details.
3. Enter the plan name, description and monthly price, select the group and review **Active**. Review the price and currency before saving. A connected provider can create a product and recurring price.
4. Verify the group and provider status on the package list. Use a test account to check [Membership](../user-guide/membership.md) and effective access.

!!! note "Create is disabled"
    The current package editor disables creation when the public payment configuration is missing, even though its warning refers to local packages. The admin API supports local packages. Existing packages can still be used with vouchers.

## Payment configuration

The subscription feature switch and the payment provider configuration are separate. The package editor has no field for Stripe secrets. Authorized administrators can supply the server settings through a protected [settings transfer](system-configuration.md#backups).

| Server setting | Use |
| --- | --- |
| `payment.enabled` | Enable payment processing. |
| `payment.stripe_publishable_key` | Public key used by the client. |
| `payment.stripe_secret_key` | Server credential. Keep private. |
| `payment.stripe_webhook_secret` | Verify signed events for this endpoint. Keep private. |

The Streamarr callback is `/api/subscriptions/webhooks/stripe` on the public HTTPS server. The payment integration handles invoice payment success and failure and subscription changes. Keep test and live credentials separate. The API reads payment configuration at startup. Verify with a test configuration before offering plans to users.

### Customer access and delivery

Streamarr links each Stripe customer to a local user ID and keeps test and live customers separate. Changing an email address cannot transfer saved cards or invoices. Existing subscriptions retain their provider references. A legacy customer found by email alone grants no access to billing data. Users may need to add their payment method again.

If checkout loses its response, retry with the same package and payment method. Streamarr reuses the pending operation. After 23 hours, reconcile an unresolved request against the Stripe dashboard before attempting another charge. The provider subscription includes the local subscription ID in `streamarr_subscription`.

A signed notification can reach the server before Stripe returns the subscription ID. The endpoint returns HTTP 503 in this case. Stripe can retry delivery. The server records the event ID in the transaction that updates the subscription. Check webhook deliveries if access stays pending.

## Vouchers

Open **Vouchers → Create Code**. Choose a package, **Duration (days)** and maximum **Uses**. **Valid until** controls the deadline for redemption. It is separate from the membership duration. Leave **Custom code** empty for a generated code. **Note** is for administrators.

Use **Batch Generate** for multiple codes. Set the number of codes and an optional prefix. Treat **Export CSV** as sensitive because it can contain redeemable codes.

A user enters the code under **Membership → Redeem Voucher**. If the account already has an incompatible plan, check the conflict before issuing another code.
