// sbx register <token> # <token> is the server token which
//                      # connects to the server for streaming or uploading
//
// sbx upload <file>    # uploads the file

use std::new::TcpStream;

fn main() {
    let host = "localhost:8080";
    let mut stream = TcpStream::connect(host)?;

    println!("Hello, world!");
}
