// HOST LINK bridge (C++ EXE) for CARD PROCESS SYSTEM.
//
//   CPS (Python) --TCP 127.0.0.1:2000--> this EXE --TCP 192.168.1.1:8501--> KV X310 PLC
//
// CPS speaks Keyence KV Host Link ASCII. Commands arrive CR (\r) terminated
// (CPS sends "RD R1500\r"); PLC replies are CRLF terminated. This bridge is
// a transparent, serialised passthrough: one command in, one reply line out,
// exactly like the direct CPS -> PLC socket, with auto-reconnect to the PLC
// after a drop. Two local-only commands are intercepted (never forwarded):
//   PING    -> PONG HOSTLINKBRIDGE 1.0 plc=connected|disconnected
//   STATUS  -> STATUS HOSTLINKBRIDGE 1.0 plc=connected|disconnected
// On any upstream PLC failure the bridge answers "E7" (Host Link expansion
// error) for that command and reconnects to the PLC on the next command,
// so CPS keeps its connection and reports a PLC error instead of churning.
//
// Build:  build.bat   (CMake if present, else g++/MinGW)
// Usage:  HostLinkBridge.exe [--plc-ip 192.168.1.1] [--plc-port 8501]
//                             [--listen-ip 127.0.0.1] [--listen-port 2000]
//                             [--timeout-ms 5000] [--verbose]
//         HostLinkBridge.exe --self-test      (fake PLC + fake CPS, loopback)

#include <winsock2.h>
#include <ws2tcpip.h>

#include <atomic>
#include <cerrno>
#include <cstdint>
#include <csignal>
#include <cstring>
#include <iostream>
#include <mutex>
#include <string>
#include <thread>
#include <vector>

#ifdef _MSC_VER
#pragma comment(lib, "ws2_32.lib")
#endif

namespace {

constexpr const char* kVersion = "1.0.0";
constexpr size_t kMaxLine = 8192;

std::atomic<bool> g_stop{false};

void onSignal(int) { g_stop = true; }

std::string trimCopy(const std::string& s) {
    size_t b = s.find_first_not_of(" \t\r\n");
    if (b == std::string::npos) return "";
    size_t e = s.find_last_not_of(" \t\r\n");
    return s.substr(b, e - b + 1);
}

std::string upperCopy(std::string s) {
    for (char& c : s) {
        if (c >= 'a' && c <= 'z') c = static_cast<char>(c - 'a' + 'A');
    }
    return s;
}

bool sendAll(SOCKET sock, const std::string& data) {
    size_t sent = 0;
    while (sent < data.size()) {
        int n = ::send(sock, data.data() + sent,
                       static_cast<int>(data.size() - sent), 0);
        if (n <= 0) return false;
        sent += static_cast<size_t>(n);
    }
    return true;
}

// Pull one line (terminated by \r or \n; empty lines skipped, so CRLF works)
// out of `buffer`, receiving more from `sock` as needed. Returns false on
// EOF / timeout / socket error. `buffer` keeps any partial trailing data.
bool readLine(SOCKET sock, std::string& buffer, std::string& line) {
    char chunk[4096];
    for (;;) {
        bool consumedEmpty = false;
        for (size_t i = 0; i < buffer.size(); ++i) {
            if (buffer[i] == '\r' || buffer[i] == '\n') {
                line = buffer.substr(0, i);
                buffer.erase(0, i + 1);
                if (!trimCopy(line).empty()) return true;
                consumedEmpty = true;  // second half of a CRLF: rescan buffer
                break;
            }
        }
        if (consumedEmpty) continue;  // look again before blocking in recv()
        if (buffer.size() > kMaxLine) return false;
        int n = ::recv(sock, chunk, sizeof(chunk), 0);
        if (n <= 0) return false;
        buffer.append(chunk, static_cast<size_t>(n));
    }
}

struct Config {
    std::string plcIp = "192.168.1.1";
    int plcPort = 8501;
    std::string listenIp = "127.0.0.1";
    int listenPort = 2000;
    int timeoutMs = 5000;
    bool verbose = false;
};

bool parsePort(const std::string& text, int& port) {
    if (text.empty()) return false;
    char* end = nullptr;
    long v = std::strtol(text.c_str(), &end, 10);
    if (end == text.c_str() || *end != '\0' || v < 1 || v > 65535) return false;
    port = static_cast<int>(v);
    return true;
}

class Bridge {
  public:
    explicit Bridge(const Config& cfg) : cfg_(cfg) {}

    ~Bridge() { closePlcLocked(); }

    // Bind the listen socket; returns the bound port (0 port = ephemeral).
    int listen(int& lastError) {
        listenSock_ = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (listenSock_ == INVALID_SOCKET) { lastError = WSAGetLastError(); return -1; }
        BOOL yes = TRUE;
        ::setsockopt(listenSock_, SOL_SOCKET, SO_REUSEADDR,
                     reinterpret_cast<const char*>(&yes), sizeof(yes));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(static_cast<u_short>(cfg_.listenPort));
        if (::inet_pton(AF_INET, cfg_.listenIp.c_str(), &addr.sin_addr) != 1) {
            lastError = WSAEINVAL;
            closeListen();
            return -1;
        }
        if (::bind(listenSock_, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR ||
            ::listen(listenSock_, 4) == SOCKET_ERROR) {
            lastError = WSAGetLastError();
            closeListen();
            return -1;
        }
        sockaddr_in bound{};
        int len = sizeof(bound);
        if (::getsockname(listenSock_, reinterpret_cast<sockaddr*>(&bound), &len) == 0) {
            return ntohs(bound.sin_port);
        }
        return cfg_.listenPort;
    }

    void closeListen() {
        if (listenSock_ != INVALID_SOCKET) {
            ::closesocket(listenSock_);
            listenSock_ = INVALID_SOCKET;
        }
    }

    void serve() {
        while (!g_stop.load()) {
            fd_set rfds;
            FD_ZERO(&rfds);
            FD_SET(listenSock_, &rfds);
            timeval tv{0, 250000};  // 250 ms so Ctrl-C stays responsive
            int ready = ::select(0, &rfds, nullptr, nullptr, &tv);
            if (ready <= 0) continue;
            sockaddr_in peer{};
            int len = sizeof(peer);
            SOCKET client = ::accept(listenSock_, reinterpret_cast<sockaddr*>(&peer), &len);
            if (client == INVALID_SOCKET) continue;
            char ip[INET_ADDRSTRLEN] = "";
            ::inet_ntop(AF_INET, &peer.sin_addr, ip, sizeof(ip));
            std::cout << "[HOSTLINK] CPS connected from " << ip << "\n";
            std::thread([this, client] { handleClient(client); }).detach();
        }
        closeListen();
    }

    // One Host Link transaction. Serialised: the KV PLC socket carries a
    // single request/response at a time, exactly as the Python KVClient lock
    // did when CPS talked to the PLC directly.
    std::string transact(const std::string& rawCommand) {
        std::string cmd = trimCopy(rawCommand);
        std::string upper = upperCopy(cmd);
        if (upper == "PING") {
            return std::string("PONG HOSTLINKBRIDGE ") + kVersion +
                   (plcConnected_.load() ? " plc=connected" : " plc=disconnected");
        }
        if (upper == "STATUS") {
            return std::string("STATUS HOSTLINKBRIDGE ") + kVersion +
                   (plcConnected_.load() ? " plc=connected" : " plc=disconnected");
        }
        if (cmd.empty()) return "E1";
        std::lock_guard<std::mutex> lock(plcMutex_);
        if (!ensurePlcLocked()) return "E7";
        // CPS terminates Host Link commands with a single CR; keep that.
        if (!sendAll(plcSock_, cmd + "\r")) {
            closePlcLocked();
            log("PLC send failed; dropped PLC connection");
            return "E7";
        }
        std::string reply;
        if (!readLine(plcSock_, plcRx_, reply)) {
            closePlcLocked();
            log("PLC reply failed/timeout; dropped PLC connection");
            return "E7";
        }
        reply = trimCopy(reply);
        if (cfg_.verbose) std::cout << "[HOSTLINK] " << cmd << " -> " << reply << "\n";
        return reply.empty() ? std::string("E7") : reply;
    }

    bool plcConnected() const { return plcConnected_.load(); }

    void closePlc() {
        std::lock_guard<std::mutex> lock(plcMutex_);
        closePlcLocked();
    }

  private:
    void log(const char* text) { std::cout << "[HOSTLINK] " << text << "\n"; }

    void closePlcLocked() {
        if (plcSock_ != INVALID_SOCKET) {
            ::shutdown(plcSock_, SD_BOTH);
            ::closesocket(plcSock_);
            plcSock_ = INVALID_SOCKET;
        }
        plcRx_.clear();
        plcConnected_ = false;
    }

    bool ensurePlcLocked() {
        if (plcSock_ != INVALID_SOCKET) return true;
        SOCKET sock = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (sock == INVALID_SOCKET) return false;
        DWORD timeout = static_cast<DWORD>(cfg_.timeoutMs);
        ::setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO,
                     reinterpret_cast<const char*>(&timeout), sizeof(timeout));
        ::setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO,
                     reinterpret_cast<const char*>(&timeout), sizeof(timeout));
        BOOL nodelay = TRUE;
        ::setsockopt(sock, IPPROTO_TCP, TCP_NODELAY,
                     reinterpret_cast<const char*>(&nodelay), sizeof(nodelay));
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(static_cast<u_short>(cfg_.plcPort));
        if (::inet_pton(AF_INET, cfg_.plcIp.c_str(), &addr.sin_addr) != 1 ||
            ::connect(sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
            ::closesocket(sock);
            return false;
        }
        plcSock_ = sock;
        plcRx_.clear();
        plcConnected_ = true;
        std::cout << "[HOSTLINK] Connected to PLC at " << cfg_.plcIp << ":"
                  << cfg_.plcPort << "\n";
        return true;
    }

    void handleClient(SOCKET client) {
        std::string buffer;
        std::string line;
        while (!g_stop.load()) {
            if (!readLine(client, buffer, line)) break;
            std::string cmd = trimCopy(line);
            if (cmd.empty()) continue;
            std::string reply = transact(cmd);
            if (!sendAll(client, reply + "\r\n")) break;
        }
        ::shutdown(client, SD_BOTH);
        ::closesocket(client);
        std::cout << "[HOSTLINK] CPS disconnected\n";
    }

    Config cfg_;
    SOCKET listenSock_ = INVALID_SOCKET;
    SOCKET plcSock_ = INVALID_SOCKET;
    std::string plcRx_;
    std::mutex plcMutex_;
    std::atomic<bool> plcConnected_{false};
};

void printUsage() {
    std::cout
        << "HOST LINK bridge " << kVersion << "\n"
        << "  CPS --TCP <listen-ip>:<listen-port>--> bridge --TCP <plc-ip>:<plc-port>--> KV PLC\n"
        << "Options:\n"
        << "  --plc-ip IP          PLC address       (default 192.168.1.1)\n"
        << "  --plc-port PORT      PLC Host Link port (default 8501)\n"
        << "  --listen-ip IP       CPS-facing bind   (default 127.0.0.1)\n"
        << "  --listen-port PORT   CPS-facing port   (default 2000)\n"
        << "  --timeout-ms MS      PLC socket timeout (default 5000)\n"
        << "  --verbose            Log every Host Link transaction\n"
        << "  --self-test          Loopback test against a fake PLC, then exit\n"
        << "  --help               This text\n";
}

// ---------------------------------------------------------------- self-test
SOCKET makeListener(const char* ip, int port, int& boundPort) {
    SOCKET sock = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (sock == INVALID_SOCKET) return INVALID_SOCKET;
    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(static_cast<u_short>(port));
    ::inet_pton(AF_INET, ip, &addr.sin_addr);
    if (::bind(sock, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR ||
        ::listen(sock, 4) == SOCKET_ERROR) {
        ::closesocket(sock);
        return INVALID_SOCKET;
    }
    sockaddr_in bound{};
    int len = sizeof(bound);
    boundPort = (::getsockname(sock, reinterpret_cast<sockaddr*>(&bound), &len) == 0)
                    ? ntohs(bound.sin_port)
                    : port;
    return sock;
}

void fakePlcServe(SOCKET listener) {
    while (!g_stop.load()) {
        fd_set rfds;
        FD_ZERO(&rfds);
        FD_SET(listener, &rfds);
        timeval tv{0, 250000};
        if (::select(0, &rfds, nullptr, nullptr, &tv) <= 0) continue;
        SOCKET conn = ::accept(listener, nullptr, nullptr);
        if (conn == INVALID_SOCKET) continue;
        std::string buffer, line;
        while (readLine(conn, buffer, line)) {
            std::string cmd = trimCopy(line);
            std::string reply = "E1";
            if (cmd == "?K") reply = "59";            // KV-X310
            else if (cmd == "RD R1500") reply = "1";
            else if (cmd == "RD DM50.D") reply = "0000005000";
            else if (cmd.rfind("WR ", 0) == 0) reply = "OK";
            sendAll(conn, reply + "\r\n");
        }
        ::closesocket(conn);
    }
    ::closesocket(listener);
}

bool expectReply(SOCKET client, std::string& buffer, const std::string& want,
                 const char* label) {
    std::string got;
    bool ok = readLine(client, buffer, got) && trimCopy(got) == want;
    std::cout << (ok ? "  PASS " : "  FAIL ") << label << " -> "
              << (got.empty() ? std::string("(no reply)") : trimCopy(got)) << "\n";
    return ok;
}

int runSelfTest() {
    int fakePort = 0;
    SOCKET fakeListener = makeListener("127.0.0.1", 0, fakePort);
    if (fakeListener == INVALID_SOCKET) {
        std::cout << "self-test: cannot bind fake PLC\n";
        return 1;
    }
    std::thread fakeThread(fakePlcServe, fakeListener);

    Config cfg;
    cfg.plcIp = "127.0.0.1";
    cfg.plcPort = fakePort;
    cfg.listenPort = 0;  // ephemeral
    Bridge bridge(cfg);
    int err = 0;
    int bridgePort = bridge.listen(err);
    if (bridgePort < 0) {
        std::cout << "self-test: bridge listen failed\n";
        g_stop = true;
        fakeThread.join();
        return 1;
    }
    std::thread bridgeThread([&bridge] { bridge.serve(); });

    bool ok = true;
    for (int round = 0; round < 2 && ok; ++round) {  // 2nd round = CPS reconnect
        SOCKET client = ::socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        sockaddr_in addr{};
        addr.sin_family = AF_INET;
        addr.sin_port = htons(static_cast<u_short>(bridgePort));
        ::inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
        if (::connect(client, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == SOCKET_ERROR) {
            std::cout << "  FAIL connect to bridge\n";
            ::closesocket(client);
            ok = false;
            break;
        }
        std::string buffer;
        sendAll(client, "?K\r");  // CPS style: CR only
        ok &= expectReply(client, buffer, "59", "?K via bridge (fake PLC)");
        sendAll(client, "RD R1500\r\n");  // CRLF style also accepted
        ok &= expectReply(client, buffer, "1", "RD R1500 via bridge");
        sendAll(client, "PING\r");
        std::string pong;
        bool pongOk = readLine(client, buffer, pong) &&
                      trimCopy(pong).rfind("PONG HOSTLINKBRIDGE", 0) == 0;
        std::cout << (pongOk ? "  PASS " : "  FAIL ") << "PING intercepted -> "
                  << trimCopy(pong) << "\n";
        ok &= pongOk;
        sendAll(client, "WR R1508 1\r");
        ok &= expectReply(client, buffer, "OK", "WR R1508 1 via bridge");
        ::closesocket(client);
    }

    g_stop = true;
    bridge.closePlc();       // EOF unblocks the fake PLC's recv()
    bridge.closeListen();
    bridgeThread.join();
    fakeThread.join();
    std::cout << "self-test: " << (ok ? "PASS" : "FAIL") << "\n";
    return ok ? 0 : 1;
}

}  // namespace

int main(int argc, char* argv[]) {
    std::cout << std::unitbuf;  // operator console: log lines appear immediately
    Config cfg;
    bool selfTest = false;
    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto next = [&](const char* name) -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "Missing value for " << name << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--help" || arg == "-h") { printUsage(); return 0; }
        else if (arg == "--plc-ip") cfg.plcIp = next("--plc-ip");
        else if (arg == "--plc-port") {
            if (!parsePort(next("--plc-port"), cfg.plcPort)) { std::cerr << "Invalid --plc-port\n"; return 2; }
        }
        else if (arg == "--listen-ip") cfg.listenIp = next("--listen-ip");
        else if (arg == "--listen-port") {
            if (!parsePort(next("--listen-port"), cfg.listenPort)) { std::cerr << "Invalid --listen-port\n"; return 2; }
        }
        else if (arg == "--timeout-ms") {
            // Clamp: 0/garbage must never become an infinite recv timeout,
            // or one stuck transaction would wedge the serialised PLC lock.
            int ms = std::atoi(next("--timeout-ms").c_str());
            cfg.timeoutMs = ms < 100 ? 100 : (ms > 60000 ? 60000 : ms);
        }
        else if (arg == "--verbose") cfg.verbose = true;
        else if (arg == "--self-test") selfTest = true;
        else { std::cerr << "Unknown option: " << arg << "\n"; printUsage(); return 2; }
    }

    WSADATA wsa{};
    if (::WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        std::cerr << "WSAStartup failed\n";
        return 1;
    }
    std::signal(SIGINT, onSignal);
    std::signal(SIGTERM, onSignal);

    int exitCode = 0;
    if (selfTest) {
        exitCode = runSelfTest();
    } else {
        Bridge bridge(cfg);
        int err = 0;
        int port = bridge.listen(err);
        if (port < 0) {
            std::cerr << "[HOSTLINK] Cannot listen on " << cfg.listenIp << ":"
                      << cfg.listenPort << " (WSA error " << err << ")\n";
            exitCode = 1;
        } else {
            std::cout << "[HOSTLINK] HOST LINK bridge " << kVersion << " listening on "
                      << cfg.listenIp << ":" << port << " -> PLC " << cfg.plcIp << ":"
                      << cfg.plcPort << "  (Ctrl-C to stop)\n";
            bridge.serve();
        }
    }
    ::WSACleanup();
    return exitCode;
}
