# file-transfer-mcp

An MCP server that lets AI clients upload local files and folders and share them with recipients through Google Drive.

## Features

- Upload one file, multiple files, or an entire folder
- Preserve folder structure and original file names
- Group uploads into a reusable transfer
- Preview and confirm recipients and message text before sending
- Check transfer status and current access
- Filter symbolic links, system junk, and secret-looking files
- Use a pluggable provider architecture

## MCP Tools

| Tool | Description |
|---|---|
| `upload_file` | Upload one local file and create or extend a transfer. |
| `upload_multiple_files` | Validate and upload multiple local files in one transfer. |
| `upload_folder` | Upload a folder while preserving its subfolder structure. |
| `send_transfer` | Preview or send a transfer after explicit confirmation. |
| `get_transfer_link` | Get the transfer link and recipients who have access. |
| `get_transfer_status` | Get upload state, files, size, recipients, and errors. |

Upload tools return a `transfer_id`. Reuse it to add more items to the same unsent transfer.

### Confirmation flow

Calling `send_transfer` without `confirmation_token` does not send anything. It returns a preview and token; the AI client must show the preview to the user and obtain explicit approval. A second call with the same arguments and token performs the share operation. The token is bound to the transfer contents, recipients, subject, and message.

## Requirements

- Python 3.10 or newer
- A Google Cloud project with Google Drive API enabled
- OAuth credentials for a Desktop app

## Installation

```bash
cd file-transfer-mcp
python -m venv .venv

# Linux/macOS
source .venv/bin/activate

# Windows
.venv\Scripts\activate

pip install -e ".[dev]"
```

## Google OAuth Setup

1. Create or select a project in [Google Cloud Console](https://console.cloud.google.com/).
2. Enable **Google Drive API** under **APIs & Services → Library**.
3. Configure the OAuth consent screen and add your Google account under **Test users**.
4. Create OAuth client credentials of type **Desktop app**.
5. Download the JSON file and set `GOOGLE_OAUTH_CLIENT_FILE` to its path.
6. Run the local authorization flow:

```bash
python -m file_transfer_mcp.auth
```

The requested scope is `drive.file`, so the server can access only files it creates and not the rest of your Drive.

> During OAuth app testing, Google may expire refresh tokens. If `auth_required` is returned, rerun the authorization command.

## MCP Client Configuration

The repository includes shareable MCP configuration examples:

- `.mcp.json` uses the project virtual environment for MCP clients that support project-root `mcpServers` configuration.
- `.vscode/mcp.json` configures the server for VS Code Copilot Agent mode.

Both configurations start the server with the Windows virtual-environment interpreter
`.venv/Scripts/python.exe`. For macOS/Linux, update the command to
`.venv/bin/python` (or the absolute path to the selected interpreter). OAuth defaults
remain `~/.file_transfer_mcp/client_secret.json` and `~/.file_transfer_mcp/token.json`;
set `GOOGLE_OAUTH_CLIENT_FILE` in the host configuration when the client JSON is elsewhere.

Example Claude Desktop configuration:

```json
{
  "mcpServers": {
    "file-transfer": {
      "command": "/absolute/path/to/file-transfer-mcp/.venv/bin/python",
      "args": ["-m", "file_transfer_mcp"],
      "env": {
        "GOOGLE_OAUTH_CLIENT_FILE": "/absolute/path/to/client_secret.json"
      }
    }
  }
}
```

On Windows, use `.venv\\Scripts\\python.exe` for the command.

Claude Code example:

```bash
claude mcp add file-transfer \
  -e GOOGLE_OAUTH_CLIENT_FILE=/absolute/path/to/client_secret.json \
  -- /absolute/path/to/.venv/bin/python -m file_transfer_mcp
```

You can also inspect the server with the MCP Inspector:

```bash
npx @modelcontextprotocol/inspector /absolute/path/to/.venv/bin/python -m file_transfer_mcp
```

## Usage Examples

- “Upload `/absolute/path/report.pdf` and share it with example@gmail.com.”
- “Upload my `~/Documents` folder and share it with example@gmail.com with the message ‘Attached are the documents.’”
- “Upload these files and share them with example@gmail.com: …”
- “What is the status of this transfer?”

Paths must be absolute or start with `~`.

## Environment Variables

| Variable | Default | Purpose |
|---|---|---|
| `GOOGLE_OAUTH_CLIENT_FILE` | `~/.file_transfer_mcp/client_secret.json` | OAuth client JSON |
| `GOOGLE_TOKEN_FILE` | `~/.file_transfer_mcp/token.json` | Local OAuth token |
| `FTM_HOME` | `~/.file_transfer_mcp` | Server state directory |
| `FTM_ALLOWED_ROOTS` | Home directory | Colon-separated allowed roots (`;` on Windows) |
| `FTM_MAX_FILE_MB` | `2048` | Maximum file size |
| `FTM_MAX_FILES` | `500` | Maximum files in one operation |
| `FTM_MAX_RECIPIENTS` | `10` | Maximum recipients |
| `FTM_CHUNK_MB` | `8` | Upload chunk size |
| `FTM_PROVIDER` | `drive` | Active provider |
| `FTM_LOG_LEVEL` | `INFO` | stderr log level |

## Security

- OAuth credentials and tokens should remain local and are excluded by `.gitignore`.
- File access is restricted to `FTM_ALLOWED_ROOTS`.
- Secret-looking files, symbolic links, `.git`, `node_modules`, and system junk are skipped and reported.
- Sharing grants access only to specified recipients, not a public link.
- State and token files use restrictive permissions when supported by the operating system.

## Known Limitations

- Google Drive sharing email is not guaranteed to support a separate subject line; `subject` is included as the first line of the personal message.
- Google Drive storage quotas apply to the connected account.
- Transfers do not automatically expire.
- Recipient addresses must be compatible with Google Drive sharing.
- The JUMBOmail provider is currently a stub because no documented public upload/share API was found.

## Testing

```bash
python -m unittest discover -s tests -v
# or
pytest
```

Some server tests are skipped when MCP dependencies are unavailable. Install the development dependencies before running the full suite:

```bash
pip install -e ".[dev]"
```

## Project Structure

```text
src/file_transfer_mcp/
  server.py          MCP tool definitions
  service.py         Transfer orchestration
  validation.py      Path and input validation
  config.py          Environment configuration
  models.py          Data models
  state.py           Local transfer state
  errors.py          Structured transfer errors
  auth.py            OAuth authorization flow
  providers/
    base.py          Provider interface
    drive.py         Google Drive provider
    jumbomail.py     Placeholder provider
tests/
```

## Provider Architecture

The Google Drive implementation uses the `TransferProvider` interface. A new provider can be added by implementing that interface, registering it in `providers/__init__.py`, and selecting it with `FTM_PROVIDER`.
