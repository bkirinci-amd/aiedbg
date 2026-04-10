# AIEDBG CLI Fix & Documentation Restructure Design

## Overview

Restructure aiedbg package to provide seamless installation and deployment on farm hosts, following the aiehlc documentation pattern with streamlined user experience.

## Problem Statement

Current aiedbg installation fails on farm hosts despite working locally. The README is too long (200+ lines) and requires users to understand complex build processes before getting started. Need immediate-use capability like aiehlc project.

## Design Goals

1. **One-command installation:** `pip install http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git`
2. **One-command deployment:** `aiedbg-deploy --board vek280-4 --farm muscaria18`
3. **Streamlined documentation:** <6 lines each for install/deploy/run
4. **Zero-setup debugging:** Pre-built ELFs for immediate use
5. **AI integration:** <5 lines Claude Code example

## Implementation Plan

### 1. Documentation Restructure

**New Structure:**
- `README_shortened.md` - Final streamlined version following aiehlc pattern
- `buildfromsrc.md` - All build-from-source details moved here
- Current `README.md` - Keep as reference during transition

**Content Guidelines:**
- Install: <6 lines
- Deploy: <6 lines
- Run Commands: <6 lines
- Claude Code Integration: <5 lines

### 2. Pre-built ELF Strategy

**Release Folder:**
```
./release/
├── vek280_debug_server.elf          # Pre-built for VEK280
├── vck190_debug_server.elf          # Pre-built for VCK190
├── vek385_debug_server.elf          # Pre-built for VEK385
└── checksums.txt                    # Verification
```

**Build Process:**
- Extract build logic from current README
- Create automated build script for release ELFs
- Add board type detection

### 3. Git Installation Support

**Package Configuration:**
- Update `pyproject.toml` with proper git installation support
- Add `[project.urls]` section
- Ensure `pip install http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git` works
- Test from farm hosts

### 4. One-Command Deployment

**New Script: `aiedbg-deploy`**
```bash
aiedbg-deploy --board vek280-4 --farm muscaria18 [--customer-elf path] [--boot-bin path]
```

**Functionality:**
- Auto-select appropriate pre-built ELF based on board type
- Wrap existing `aie_debug_attach.py` logic
- Handle SSH to farm host automatically
- Verify TCP connection
- Start CLI session

**Implementation:**
- Add console script in pyproject.toml
- Create `aiedbg/deploy.py` module
- Preserve existing `clients/aie_debug_attach.py` for advanced use

### 5. CLI Robustness

**Current State:** JSON mode works, CLI functions properly
**Improvements:**
- Better error handling for farm environments
- Network connectivity diagnostics
- Environment validation
- Clear error messages with troubleshooting hints

### 6. Claude Code Integration

**Documentation Addition:**
```
PROMPT: Read example/resnet_debug_adapter/TCP_WITH_AI_AGENT.md.
AIE app stuck on vek280-4. Debug server at 10.10.70.10.
Farm host: muscaria18. Find root cause using TCP debug tools.
```

## Success Criteria

1. `pip install http://gitenterprise.xilinx.com/SSW-SIP/aiedbg.git` works from any farm host
2. `aiedbg-deploy --board vek280-4 --farm muscaria18` deploys and connects in one command
3. README_shortened.md is concise like aiehlc with immediate getting-started flow
4. Pre-built ELFs enable zero-setup debugging
5. Claude Code example works for AI-assisted debugging

## Risk Mitigation

- Keep current README.md during transition
- Test git installation on actual farm hosts
- Validate pre-built ELFs work across board types
- Preserve all existing functionality in new deployment script

## Files to Create/Modify

- `README_shortened.md` - New streamlined documentation
- `buildfromsrc.md` - Extracted build instructions
- `release/` - Pre-built ELF directory
- `aiedbg/deploy.py` - One-command deployment script
- `pyproject.toml` - Enhanced for git installation