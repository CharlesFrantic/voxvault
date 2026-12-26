import CoreAudio
import Foundation

// VoxVault Native macOS 14.4+ Core Audio Process Tap Helper
// Captures global system audio without any virtual audio driver (zero BlackHole required)
// and streams mono 16kHz float32 PCM directly to stdout.

var targetRate: Double = 16000.0
let args = CommandLine.arguments
if let idx = args.firstIndex(of: "--rate"), idx + 1 < args.count, let r = Double(args[idx + 1]) {
    targetRate = r
}

@available(macOS 14.2, *)
final class SystemAudioTapStreamer {
    private var tapID: AudioObjectID = kAudioObjectUnknown
    private var aggID: AudioObjectID = kAudioObjectUnknown
    private var ioProcID: AudioDeviceIOProcID?
    private var srcRate: Double = 48000.0
    private var srcChannels: Int = 2
    private var fracPos: Double = 0.0

    func start() -> Bool {
        let tapDesc = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
        tapDesc.isPrivate = true
        tapDesc.muteBehavior = .unmuted

        var outTap = AudioObjectID(kAudioObjectUnknown)
        let st1 = AudioHardwareCreateProcessTap(tapDesc, &outTap)
        guard st1 == noErr else {
            fputs("AudioHardwareCreateProcessTap failed: \(st1)\n", stderr)
            return false
        }
        tapID = outTap

        // Query tap ASBD for exact sample rate & channel count
        var asbd = AudioStreamBasicDescription()
        var propSize = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
        var addr = AudioObjectPropertyAddress(
            mSelector: kAudioTapPropertyFormat,
            mScope: kAudioObjectPropertyScopeGlobal,
            mElement: kAudioObjectPropertyElementMain
        )
        if AudioObjectGetPropertyData(tapID, &addr, 0, nil, &propSize, &asbd) == noErr {
            if asbd.mSampleRate > 0 { srcRate = asbd.mSampleRate }
            if asbd.mChannelsPerFrame > 0 { srcChannels = Int(asbd.mChannelsPerFrame) }
        }

        let aggDesc: [String: Any] = [
            kAudioAggregateDeviceNameKey as String: "VoxVaultSystemTapAgg",
            kAudioAggregateDeviceUIDKey as String: UUID().uuidString,
            kAudioAggregateDeviceIsPrivateKey as String: true,
            kAudioAggregateDeviceIsStackedKey as String: false,
            kAudioAggregateDeviceTapListKey as String: [
                [kAudioSubTapUIDKey as String: tapDesc.uuid.uuidString]
            ],
        ]
        var outAgg = AudioObjectID(kAudioObjectUnknown)
        let st2 = AudioHardwareCreateAggregateDevice(aggDesc as CFDictionary, &outAgg)
        guard st2 == noErr else {
            fputs("AudioHardwareCreateAggregateDevice failed: \(st2)\n", stderr)
            AudioHardwareDestroyProcessTap(tapID)
            return false
        }
        aggID = outAgg

        let step = srcRate / targetRate
        let channels = max(1, srcChannels)

        let ioBlock: AudioDeviceIOBlock = { [weak self] _, inInputData, _, _, _ in
            guard let self = self else { return }
            let bufList = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: inInputData))
            guard let firstBuf = bufList.first, let mData = firstBuf.mData else { return }
            let floatCount = Int(firstBuf.mDataByteSize) / MemoryLayout<Float>.size
            guard floatCount >= channels else { return }

            let ptr = mData.assumingMemoryBound(to: Float.self)
            let frameCount = floatCount / channels
            var mono = [Float](repeating: 0, count: frameCount)
            if channels == 1 {
                for i in 0..<frameCount { mono[i] = ptr[i] }
            } else {
                let inv = 1.0 / Float(channels)
                for i in 0..<frameCount {
                    var sum: Float = 0
                    let base = i * channels
                    for c in 0..<channels { sum += ptr[base + c] }
                    mono[i] = sum * inv
                }
            }

            // Linear downsample to targetRate (16kHz)
            var outSamples: [Float] = []
            outSamples.reserveCapacity(Int(Double(frameCount) / step) + 2)
            var pos = self.fracPos
            while pos < Double(frameCount - 1) {
                let idx = Int(pos)
                let frac = Float(pos - Double(idx))
                let s = mono[idx] * (1.0 - frac) + mono[idx + 1] * frac
                outSamples.append(s)
                pos += step
            }
            self.fracPos = pos - Double(frameCount)
            if self.fracPos < 0 { self.fracPos = 0 }

            outSamples.withUnsafeBytes { rawBuf in
                if let baseAddr = rawBuf.baseAddress {
                    _ = fwrite(baseAddr, 1, rawBuf.count, stdout)
                    fflush(stdout)
                }
            }
        }

        var procID: AudioDeviceIOProcID?
        let st3 = AudioDeviceCreateIOProcIDWithBlock(&procID, aggID, nil, ioBlock)
        guard st3 == noErr, let validProc = procID else {
            fputs("AudioDeviceCreateIOProcIDWithBlock failed: \(st3)\n", stderr)
            stop()
            return false
        }
        ioProcID = validProc
        let st4 = AudioDeviceStart(aggID, validProc)
        return st4 == noErr
    }

    func stop() {
        if let p = ioProcID, aggID != kAudioObjectUnknown {
            AudioDeviceStop(aggID, p)
            AudioDeviceDestroyIOProcID(aggID, p)
        }
        if aggID != kAudioObjectUnknown {
            AudioHardwareDestroyAggregateDevice(aggID)
        }
        if tapID != kAudioObjectUnknown {
            AudioHardwareDestroyProcessTap(tapID)
        }
    }
}

if #available(macOS 14.2, *) {
    let streamer = SystemAudioTapStreamer()
    signal(SIGTERM) { _ in exit(0) }
    signal(SIGINT) { _ in exit(0) }
    if !streamer.start() {
        exit(1)
    }
    RunLoop.main.run()
} else {
    fputs("Requires macOS 14.2+\n", stderr)
    exit(2)
}
