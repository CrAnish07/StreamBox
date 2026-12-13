export default function App() {
  return (
    <main className="shell">
      <header className="topbar">
        <a className="brand" href="/" aria-label="StreamBox home">
          <span className="brand-mark" aria-hidden="true">S</span>
          <span>StreamBox</span>
        </a>
        <span className="status">MVP scaffold</span>
      </header>

      <section className="intro">
        <p className="eyebrow">UPLOAD · PROCESS · SHARE</p>
        <h1>Your videos, ready to stream.</h1>
        <p className="lede">
          The upload experience and HLS playback flow will be built here. For now, this is the
          frontend starting point for the StreamBox MVP.
        </p>
      </section>

      <section className="upload-card" aria-labelledby="upload-heading">
        <div className="upload-icon" aria-hidden="true">↑</div>
        <h2 id="upload-heading">Upload a video</h2>
        <p>MP4 and MOV support will be connected to the API in the next implementation step.</p>
        <button type="button" disabled>Choose video</button>
      </section>
    </main>
  );
}
