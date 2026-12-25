use reqwest::blocking::{Client, Response, multipart};
use std::{error::Error, path::Path};

const VERIFY_ENDPOINT: &str = "/auth/verify";
const UPLOAD_ENDPOINT: &str = "/upload";

// Sbx struct stores server url and token
// later it uses to authenticate and upload the file.
pub struct Sbx {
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
        crate::config::persist(self)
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

    pub(crate) fn config_values(&self) -> (&str, &str) {
        (&self.server_url, &self.token)
    }
}
