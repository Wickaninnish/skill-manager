---
name: vercel-deploy
description: Deploy web projects to Vercel with automated CLI setup
triggers:
  - deploy
  - vercel
  - ship
version: 1.0.0
---

# Vercel Deploy

Deploy web projects to Vercel with automated CLI setup, OAuth login, build, and production deployment.

## Instructions

1. Check for `vercel` CLI, install if missing
2. Run `vercel login` for OAuth authentication
3. Run `vercel --prod` for production deployment

## Examples

### Example 1
- Input: deploy my next.js app
- Output: Setting up Vercel deployment...

### Example 2
- Input: ship to vercel
- Output: Running vercel --prod...
