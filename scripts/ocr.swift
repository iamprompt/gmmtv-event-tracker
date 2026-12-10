import CoreGraphics
import Foundation
import Vision

struct TextLine: Encodable {
    let text: String
    let x: Double
    let y: Double
    let height: Double
}

struct PosterText: Encodable {
    let lines: [TextLine]
    let dateLines: [TextLine]
}

func recognize(_ url: URL, languages: [String], correctLanguage: Bool) throws -> [TextLine] {
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    let supported = try request.supportedRecognitionLanguages()
    request.recognitionLanguages = languages.filter(supported.contains)
    request.usesLanguageCorrection = correctLanguage
    try VNImageRequestHandler(url: url).perform([request])
    return (request.results ?? []).compactMap { observation in
        guard let candidate = observation.topCandidates(1).first else { return nil }
        let box = observation.boundingBox
        return TextLine(text: candidate.string, x: box.minX, y: box.minY, height: box.height)
    }
}

func readPoster(path: String) throws -> PosterText {
    let url = URL(fileURLWithPath: path)
    let lines = try recognize(url, languages: ["en-US", "th-TH"], correctLanguage: false)
    let dateLines = try recognize(url, languages: ["en-US"], correctLanguage: true)
        .filter { $0.y > 0.797 && $0.y < 0.88 }
    return PosterText(lines: lines, dateLines: dateLines)
}

do {
    let output = try CommandLine.arguments.dropFirst().map(readPoster(path:))
    FileHandle.standardOutput.write(try JSONEncoder().encode(output))
} catch {
    FileHandle.standardError.write(Data("Apple Vision OCR failed: \(error)\n".utf8))
    exit(1)
}
