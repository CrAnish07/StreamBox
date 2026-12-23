use clap::{Parser, Subcommand};
use std::path::PathBuf;

#[derive(Parser)]
#[command(name = "sbx")]
#[command(about = "StreamBox sbx command-line uploader")]
pub struct Cli {
    #[command(subcommand)]
    pub command: Commands,
}

#[derive(Subcommand)]
pub enum Commands {
    /// Register server url and token.
    /// For more info check `sbx register`
    Register { server_url: String, token: String },

    /// Upload a video file
    Upload { file: PathBuf },

    /// Stream a video file
    Stream { file: PathBuf },
}
