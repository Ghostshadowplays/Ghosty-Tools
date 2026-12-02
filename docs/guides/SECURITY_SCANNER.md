# Security Scanner Guide

Open **Security → Run Scan**. Each result is a finding with:

* **Name** and **severity:** Critical, High, Medium, Low or Informational.
* **What was found** and **why it matters.**
* **Detected configuration:** the exact result reported by the check.
* **Recommended action.**
* Whether **Ghosty Tools can resolve it safely**, and whether that change is **reversible** (its recovery classification).

Hover over a finding for a summary, or double-click it for full details.

## What is *not* reported as a vulnerability

* **Passing checks**, such as "Firewall Enabled", are listed as *Pass* (Informational).
* **Checks that could not run**, for example because of missing permissions, are listed as *Unavailable*
  (Informational). An unknown result is not evidence of a problem.
* Expected configurations, such as Windows administrative shares, Defender in passive mode alongside another
  antivirus product, or an SSH server that is running, are informational.
* Duplicate results are shown once.

## Recommendations and fixes

When a finding can be resolved, double-clicking it shows the **proposed change**, its **possible consequences** and
its **reversibility** before anything happens. On Windows, the change then goes through the recovery engine: a
preview, a snapshot, your approval, execution, verification and automatic rollback if verification fails. High-risk
changes are never applied without your approval.

Only Security-category findings that are real issues affect the System Health Score. Passing and unavailable checks
never lower it.
