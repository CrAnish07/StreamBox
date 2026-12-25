// sbx register <server> <token>    # <token> is the server token which connects
//                                  # to the <server> for streaming or uploading.
//
// sbx upload <file>                # uploads a file.
// sbx stream <file>                # streams a file (comming soon)

mod cli;
mod config;
mod sbx;
mod video;

use clap::Parser;
use std::error::Error;

use cli::{Cli, Commands};
use config::load_config;
use sbx::Sbx;
use video::its_a_video;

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
        },
        Commands::Stream { .. } => todo!()
    }

    Ok(())
}
