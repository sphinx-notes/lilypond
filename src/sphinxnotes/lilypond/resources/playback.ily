\version "2.24.3"

#(if (not (equal? (lilypond-version) "2.26.0"))
     (ly:error "Playback instrumentation requires LilyPond 2.26.0"))

#(ly:set-option 'point-and-click #t)
pointAndClickOff = #(define-void-function () ()
                     (ly:set-option 'point-and-click #t))

% Unfold before LilyPond caches music lengths, only in the playback pass.
#(set! toplevel-music-functions
   (cons (lambda (music)
           (if (ly:get-option 'print-pages)
               music
               (unfold-repeats '() music)))
         toplevel-music-functions))

#(define playback-score-counter 0)
#(define playback-score-ids (make-hash-table))

#(define (playback-write . fields)
   (let ((port (open-file
                (string-append (ly:parser-output-name) ".playback") "a")))
     (display (string-append
               (string-join (map (lambda (x) (format #f "~a" x)) fields) "\t")
               "\n") port)
     (close-port port)))

#(define (playback-main moment)
   (/ (ly:moment-main-numerator moment)
      (ly:moment-main-denominator moment)))

#(define (playback-grace moment)
   (/ (ly:moment-grace-numerator moment)
      (ly:moment-grace-denominator moment)))

#(define (playback-fraction value)
   (format #f "~a/~a" (numerator value) (denominator value)))

#(define (playback-score-id context)
   (hashq-ref playback-score-ids (ly:context-find context 'Score)))

#(define (playback-context-index context)
   (let ((parent (ly:context-parent context)))
     (if parent
         (let loop ((children (ly:context-children parent)) (index 0))
           (if (eq? (car children) context)
               index
               (loop (cdr children) (+ index 1))))
         0)))

#(define (playback-voice-path context)
   (let loop ((current context) (parts '()))
     (let ((parts (cons (format #f "~a:~a:~a"
                               (ly:context-name current)
                               (ly:context-id current)
                               (playback-context-index current))
                        parts)))
       (if (eq? (ly:context-name current) 'Score)
           (ly:string-percent-encode (string-join parts "/"))
           (loop (ly:context-parent current) parts)))))

#(define (playback-event engraver event kind)
   (let* ((context (ly:translator-context engraver))
          (origin (ly:event-property event 'origin))
          (length (ly:event-property event 'length)))
     (if (and (ly:input-location? origin) (ly:moment? length))
         (let* ((location (ly:input-file-line-char-column origin))
                (raw-file (car location))
                (file (if (is-absolute? raw-file)
                          raw-file
                          (string-append (ly-getcwd) "/" raw-file)))
                (now (ly:context-current-moment context))
                (pitch (ly:event-property event 'pitch))
                (semitones (and (ly:pitch? pitch)
                                (+ 60 (ly:pitch-semitones pitch)))))
           (playback-write
             "N" (playback-score-id context) (playback-voice-path context)
             kind
             (ly:string-percent-encode (ly:string-substitute "\\" "/" file))
             (cadr location) (caddr location)
             (playback-fraction (playback-main now))
             (playback-fraction (playback-grace now))
             (playback-fraction (playback-main length))
             (playback-fraction (playback-grace length))
             (ly:context-property context 'currentBarNumber)
             (if (and (equal? kind "note") (integer? semitones))
                 semitones "-")
             (playback-fraction
               (- (playback-main now)
                  (playback-main (ly:context-property context 'measurePosition))))))
         (ly:warning "Playback: skipping ~a event without source origin or native length"
                     kind))))

#(define playback-voice-engraver
   (make-engraver
     (listeners
       ((note-event engraver event) (playback-event engraver event "note"))
       ((rest-event engraver event) (playback-event engraver event "rest")))))

#(define (playback-score-engraver context)
   (let ((last-start #f))
     (make-engraver
       ((initialize engraver)
        (set! playback-score-counter (+ playback-score-counter 1))
        (hashq-set! playback-score-ids context playback-score-counter))
       ((stop-translation-timestep engraver)
        (let* ((now (ly:context-current-moment context))
               (position (ly:context-property context 'measurePosition))
               (start (- (playback-main now) (playback-main position)))
               (key (cons (ly:context-property context 'currentBarNumber) start)))
          (if (not (equal? key last-start))
              (begin
                (playback-write "B" (playback-score-id context)
                  (ly:context-property context 'currentBarNumber)
                  (playback-fraction start))
                (set! last-start key)))))
       ((finalize engraver)
        (let ((now (ly:context-current-moment context)))
          (playback-write "E" (playback-score-id context)
            (playback-fraction (playback-main now))
            (playback-fraction (playback-grace now)))))
       (acknowledgers
         ((bar-line-interface engraver grob source-engraver)
          (ly:grob-set-property! grob 'output-attributes
            (acons 'data-bar-boundary
              (number->string (ly:context-property context 'currentBarNumber))
              (ly:grob-property grob 'output-attributes))))))))

\layout {
  \context {
    \Score
    \consists #playback-score-engraver
  }
  \context {
    \Voice
    \consists #playback-voice-engraver
  }
  \context {
    \DrumVoice
    \consists #playback-voice-engraver
  }
}
