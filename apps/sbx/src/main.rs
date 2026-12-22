// sbx register <server> <token>    # <token> is the server token which connects
//                                  # to the <server> for streaming or uploading.
//
// sbx upload <file>                # uploads a file.
// sbx stream <file>                # streams a file (comming soon)

use clap::{Parser, Subcommand};
use reqwest::blocking::{Client, Response, multipart};
use serde::Serialize;
use std::{
    error::Error,
    fs::File,
    io::Read,
    path::{Path, PathBuf},
};

const DIR: &str = "sbx";
const VERIFY_ENDPOINT: &str = "/auth/verify";
const UPLOAD_ENDPOINT: &str = "/upload";

#[derive(Serialize, serde::Deserialize)]
struct StoredConfig {
    server_url: String,
    token: String,
}

// Sbx struct stores server url and token
// later it uses to authenticate and upload the file.
struct Sbx {
    server_url: String,
    token: String,
}

impl Sbx {
    pub fn new(server_url: String, token: String) -> Self {
        Self { server_url, token }
    }

    // Verify the token with the server.
    fn authentication(&self) -> Result<(), Box<dyn Error>> {
        let client = Client::new();

        let verify_url = format!(
            "{}{}",
            self.server_url.trim_end_matches('/'),
            VERIFY_ENDPOINT
        );

        let response = client
            .post(&verify_url)
            .json(&serde_json::json!({
                "token": self.token
            }))
            .send()?;

        if !response.status().is_success() {
            let status = response.status();
            let body = response.text()?;

            return Err(format!("Authentication failed: {} - {}", status, body).into());
        }

        println!("Authentication successful!");

        Ok(())
    }

    // Register the server after successful authentication.
    pub fn register(&self) -> Result<(), Box<dyn Error>> {
        self.authentication()?;

        self.persist()?;

        println!("Registration successful!");
        println!("Configuration saved successfully!");

        Ok(())
    }

    // Persist configuration to ~/.config/sbx/info.toml.
    fn persist(&self) -> Result<(), Box<dyn Error>> {
        let config = StoredConfig {
            server_url: self.server_url.clone(),
            token: self.token.clone(),
        };

        let toml_content = toml::to_string_pretty(&config)?;

        let config_dir = dirs::config_dir()
            .ok_or("Could not determine configuration directory")?
            .join(DIR);

        std::fs::create_dir_all(&config_dir)?;

        let config_path = config_dir.join("info.toml");

        std::fs::write(&config_path, toml_content)?;

        // Restrict directory and file permissions on Unix.
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;

            std::fs::set_permissions(&config_dir, std::fs::Permissions::from_mode(0o700))?;

            std::fs::set_permissions(&config_path, std::fs::Permissions::from_mode(0o600))?;
        }

        Ok(())
    }

    pub fn upload(&self, path: &Path) -> Result<Response, Box<dyn Error>> {
        // TODO: Later change this file name to custom file name variable
        // which will be passed via cli.
        let file = multipart::Part::file(path)?.file_name("myfile.webm");

        let form = multipart::Form::new().part("video", file);

        // Authenticate before uploading.
        self.authentication()?;

        let url = format!(
            "{}{}",
            self.server_url.trim_end_matches('/'),
            UPLOAD_ENDPOINT
        );

        let client = Client::new();

        let response = client
            .post(&url)
            .bearer_auth(&self.token)
            .multipart(form)
            .send()?;

        Ok(response)
    }
}

#[derive(Parser)]
#[command(name = "sbx")]
#[command(about = "StreamBox sbx command-line uploader")]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Register server url and token.
    /// For more info check `sbx register`
    Register { server_url: String, token: String },

    /// Upload a video file
    Upload { file: PathBuf },
}

fn main() -> Result<(), Box<dyn Error>> {
    let cli = Cli::parse();

    match cli.command {
        Commands::Register { token, server_url } => {
            println!("Server: {}", server_url);

            let sbx = Sbx::new(server_url, token);
            sbx.register()?;
        }

        Commands::Upload { file } => {
            println!("Uploading: {}", file.display());

            if !file.is_file() {
                return Err("File does not exist or is not a regular file".into());
            }

            if !its_a_video(&file) {
                return Err("Not a video. Please upload a video.".into());
            }

            let sbx = load_config()?;

            let response = sbx.upload(&file)?;

            let status = response.status();
            let body = response.text()?;

            if status.is_success() {
                println!("Upload successful!");
            } else {
                println!("Upload failed: {} - {}", status, body);
            }
        }
    }

    Ok(())
}

// Utility functions
fn its_a_video(path: &Path) -> bool {
    match infer::get_from_path(path) {
        Ok(Some(kind)) => {
            if kind.matcher_type() == infer::MatcherType::Video {
                true
            } else if is_webm(path) {
                println!("Detected video: WebM (manual signature check)");
                true
            } else {
                println!(
                    "Rejected: Not a video. Detected type: {} ({})",
                    kind.mime_type(),
                    kind.extension()
                );
                false
            }
        }

        Ok(None) => {
            if is_webm(path) {
                println!("Detected video: WebM (manual signature check)");
                true
            } else {
                println!("Rejected: Could not identify file type from its contents.");
                false
            }
        }

        Err(e) => {
            println!("Rejected: Could not read file: {}", e);
            false
        }
    }
}

/// Manually identify WebM using its EBML header and DocType.
fn is_webm(path: &Path) -> bool {
    let mut file = match File::open(path) {
        Ok(file) => file,
        Err(_) => return false,
    };

    // Read only the first 4 KB.
    let mut buffer = [0u8; 4096];

    let n = match file.read(&mut buffer) {
        Ok(n) => n,
        Err(_) => return false,
    };

    let data = &buffer[..n];

    // EBML header signature: 1A 45 DF A3
    if data.len() < 4 || data[..4] != [0x1A, 0x45, 0xDF, 0xA3] {
        return false;
    }

    // Find DocType element: 42 82
    let mut i = 4;

    while i + 3 <= data.len() {
        if data[i] == 0x42 && data[i + 1] == 0x82 {
            let size_byte = data[i + 2];

            // Decode EBML variable-length integer.
            let length = size_byte.leading_zeros() as usize + 1;

            if length > 8 || i + 2 + length > data.len() {
                return false;
            }

            let mut size = (size_byte & (0xFF >> length)) as usize;

            for j in 1..length {
                size = match size.checked_mul(256) {
                    Some(value) => value | data[i + 2 + j] as usize,
                    None => return false,
                };
            }

            let start = i + 2 + length;

            let end = match start.checked_add(size) {
                Some(end) if end <= data.len() => end,
                _ => return false,
            };

            return &data[start..end] == b"webm" || &data[start..end] == b"webm\0";
        }

        i += 1;
    }

    false
}

fn load_config() -> Result<Sbx, Box<dyn Error>> {
    let config_path = dirs::config_dir()
        .ok_or("Could not determine configuration directory")?
        .join(DIR)
        .join("info.toml");

    let config_content = std::fs::read_to_string(config_path)?;

    let config: StoredConfig = toml::from_str(&config_content)?;

    Ok(Sbx::new(config.server_url, config.token))
}
