package se.fjarrstyr.app;

import android.media.AudioFormat;
import android.media.AudioRecord;
import android.media.MediaRecorder;

import java.io.IOException;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.URL;

import javax.net.ssl.HttpsURLConnection;

/** Sends the phone's microphone to the PC, as one long upload, until it is stopped. */
final class Talker extends Thread {
    interface Listener {
        void started();
        void ended(String why);  // null if it was stopped here
    }

    private static final int RATE = 16000, PIECE = RATE / 50 * 2, TIMEOUT_MS = 6000;

    private final URL address;
    private final String cookie;
    private final Listener listener;
    private volatile boolean stopped;
    private volatile boolean paused;  // while something else needs the microphone
    private volatile Socket socket;
    private AudioRecord microphone;

    Talker(URL address, String cookie, Listener listener) {
        super("talker");
        this.address = address;
        this.cookie = cookie;
        this.listener = listener;
    }

    void finish() {
        stopped = true;
        interrupt();
    }

    void pause(boolean on) {
        paused = on;
    }

    @Override public void run() {
        String why = null;
        try {
            talk();
        } catch (IOException e) {
            why = "Mikrofonen stängdes av, för datorn svarar inte.";
        } catch (RuntimeException e) {
            why = "Det gick inte att använda mobilens mikrofon.";
        } finally {
            close();
            try {
                if (socket != null) socket.close();
            } catch (IOException ignored) { }
        }
        listener.ended(stopped ? null : why == null ? "Datorn stängde av mikrofonen." : why);
    }

    private void talk() throws IOException {
        boolean secure = "https".equals(address.getProtocol());
        int port = address.getPort() > 0 ? address.getPort() : address.getDefaultPort();
        Socket plain = new Socket();
        socket = plain;
        // Small, so that old sound is dropped on a slow network and doesn't pile up.
        plain.setSendBufferSize(8 * 1024);
        plain.setTcpNoDelay(true);
        plain.connect(new InetSocketAddress(address.getHost(), port), TIMEOUT_MS);
        if (secure) {
            socket = HttpsURLConnection.getDefaultSSLSocketFactory().createSocket(plain, address.getHost(), port, true);
            if (!HttpsURLConnection.getDefaultHostnameVerifier().verify(address.getHost(),
                    ((javax.net.ssl.SSLSocket) socket).getSession())) throw new IOException("wrong certificate");
        }
        String host = address.getHost() + (address.getPort() > 0 ? ":" + address.getPort() : "");
        OutputStream out = socket.getOutputStream();
        out.write(("POST /mic HTTP/1.1\r\nHost: " + host + "\r\nOrigin: " + address.getProtocol() + "://" + host
                + "\r\nCookie: " + cookie + "\r\nTransfer-Encoding: chunked\r\n\r\n").getBytes("UTF-8"));
        open();
        listener.started();
        byte[] head = (Integer.toHexString(PIECE) + "\r\n").getBytes("UTF-8");
        byte[] message = new byte[head.length + PIECE + 2];
        System.arraycopy(head, 0, message, 0, head.length);
        message[message.length - 2] = '\r';
        message[message.length - 1] = '\n';
        while (!stopped) {
            read(message, head.length);
            out.write(message);
            if (socket.getInputStream().available() > 0) return;  // it only answers when it has had enough
        }
        out.write("0\r\n\r\n".getBytes("UTF-8"));
        out.flush();
    }

    private void open() {
        int least = AudioRecord.getMinBufferSize(RATE, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT);
        // This source removes the echo of what the phone itself plays.
        microphone = new AudioRecord(MediaRecorder.AudioSource.VOICE_COMMUNICATION, RATE, AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT, Math.max(least, PIECE * 5));
        if (microphone.getState() != AudioRecord.STATE_INITIALIZED) throw new IllegalStateException();
        microphone.startRecording();
    }

    private void close() {
        if (microphone != null) microphone.release();
        microphone = null;
    }

    /** The next 20 ms. Silence while paused. */
    private void read(byte[] into, int at) {
        if (paused) {
            close();
            java.util.Arrays.fill(into, at, at + PIECE, (byte) 0);
            try {
                sleep(20);
            } catch (InterruptedException ignored) { }  // stopped
            return;
        }
        if (microphone == null) open();
        for (int n = 0; n < PIECE; ) {
            int got = microphone.read(into, at + n, PIECE - n);
            if (got <= 0) throw new IllegalStateException();
            n += got;
        }
    }
}
