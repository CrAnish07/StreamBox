use serde::{Deserialize, Serialize};
use std::error::Error;

use crate::sbx::Sbx;

const DIR: &str = "sbx";

#[derive(Serialize, Deserialize)]
struct StoredConfig {
    server_url: String,
    token: String,
}

// Persist configuration to ~/.config/sbx/info.toml.
pub fn persist(sbx: &Sbx) -> Result<(), Box<dyn Error>> {
    let (server_url, token) = sbx.config_values();

    let config = StoredConfig {
        server_url: server_url.to_string(),
        token: token.to_string(),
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

pub fn load_config() -> Result<Sbx, Box<dyn Error>> {
    let config_path = dirs::config_dir()
        .ok_or("Could not determine configuration directory")?
        .join(DIR)
        .join("info.toml");

    let config_content = std::fs::read_to_string(config_path)?;

    let config: StoredConfig = toml::from_str(&config_content)?;

    Ok(Sbx::new(config.server_url, config.token))
}
