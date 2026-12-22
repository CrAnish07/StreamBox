// sbx register <token> # <token> is the server token which
//                      # connects to the server for streaming or uploading
//
// sbx upload <file>    # uploads the file

use clap::{Parser, Subcommand};
use reqwest::blocking::{Client, multipart};
use std::{
    error::Error,
    fs::File,
    io::Read,
    path::{Path, PathBuf},
};

#[derive(Parser)]
#[command(name = "sbx")]
#[command(about = "StreamBox sbx command-line uploader")]
struct Cli {
    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Register a server token
    Register { token: String },

    /// Upload a video file
    Upload { file: PathBuf },
}

fn main() -> Result<(), Box<dyn Error>> {
    let cli = Cli::parse();

    match cli.command {
        Commands::Register { token } => {
            println!("Registering token: {}", token);
            // TODO: Save token locally or register it with the server.
        }

        Commands::Upload { file } => {
            println!("Uploading: {}", file.display());

            if !file.exists() {
                eprintln!("File does not exist");
                return Ok(());
            }

            if !its_a_video(&file) {
                eprintln!("Not a video. Please upload a video.");
                return Ok(());
            }

            let form = upload(&file)?;

            let client = Client::new();

            let response = client
                .post("http://127.0.0.1:3000/upload")
                .multipart(form)
                .send()?;

            println!("Status: {}", response.status());
            println!("Response: {}", response.text()?);
        }
    }

    Ok(())
}

fn upload(path: &Path) -> Result<multipart::Form, Box<dyn Error>> {
    // TODO: Later change this file name to custom file name variable
    // which should be passed via cli
    let file = multipart::Part::file(path)?.file_name("myfile.webm");

    // Prepares a Form which is later sent by multipart
    let form = multipart::Form::new().part("video", file);

    Ok(form)
}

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
