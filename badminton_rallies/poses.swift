// Body poses for every person in a stream of raw BGRA frames, using Apple's Vision framework.
// Usage: ffmpeg ... -vf fps=30,scale=W:H -pix_fmt bgra -f rawvideo - | poses W H > poses.jsonl
// One JSON line per frame: {"f": index, "p": [[x, y, confidence] * 19 joints, ...]}, x/y in 0..1,
// origin top-left. Joints are listed in JOINTS order.
import Foundation
import Vision
import CoreVideo

let JOINTS: [VNHumanBodyPoseObservation.JointName] = [
    .nose, .leftEye, .rightEye, .leftEar, .rightEar, .neck,
    .leftShoulder, .rightShoulder, .leftElbow, .rightElbow, .leftWrist, .rightWrist,
    .root, .leftHip, .rightHip, .leftKnee, .rightKnee, .leftAnkle, .rightAnkle,
]

let args = CommandLine.arguments
guard args.count == 3, let W = Int(args[1]), let H = Int(args[2]) else {
    FileHandle.standardError.write("usage: poses WIDTH HEIGHT < bgra frames\n".data(using: .utf8)!)
    exit(2)
}
let frameBytes = W * H * 4
let input = FileHandle.standardInput
var index = 0
var out = ""

var done = false
while !done { autoreleasepool {   // Vision allocates per frame: without a pool, memory grows until the OS kills it
    var data = Data()
    while data.count < frameBytes {
        let chunk = input.readData(ofLength: frameBytes - data.count)
        if chunk.isEmpty { break }
        data.append(chunk)
    }
    if data.count < frameBytes { done = true; return }

    var pb: CVPixelBuffer?
    CVPixelBufferCreate(nil, W, H, kCVPixelFormatType_32BGRA, nil, &pb)
    guard let buf = pb else { done = true; return }
    CVPixelBufferLockBaseAddress(buf, [])
    let dst = CVPixelBufferGetBaseAddress(buf)!
    let stride = CVPixelBufferGetBytesPerRow(buf)
    data.withUnsafeBytes { (src: UnsafeRawBufferPointer) in
        for row in 0..<H {
            memcpy(dst + row * stride, src.baseAddress! + row * W * 4, W * 4)
        }
    }
    CVPixelBufferUnlockBaseAddress(buf, [])

    let req = VNDetectHumanBodyPoseRequest()
    try? VNImageRequestHandler(cvPixelBuffer: buf, options: [:]).perform([req])
    var people: [String] = []
    for obs in req.results ?? [] {
        guard let pts = try? obs.recognizedPoints(.all) else { continue }
        var js: [String] = []
        for j in JOINTS {
            if let p = pts[j], p.confidence > 0 {
                js.append(String(format: "[%.4f,%.4f,%.2f]", p.location.x, 1 - p.location.y, p.confidence))
            } else {
                js.append("[0,0,0]")
            }
        }
        people.append("[" + js.joined(separator: ",") + "]")
    }
    out += "{\"f\":\(index),\"p\":[\(people.joined(separator: ","))]}\n"
    if out.count > 1 << 16 {
        FileHandle.standardOutput.write(out.data(using: .utf8)!)
        out = ""
    }
    index += 1
} }
FileHandle.standardOutput.write(out.data(using: .utf8)!)
