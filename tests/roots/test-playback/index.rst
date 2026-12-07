Interactive playback
====================

Static inline: :lily:`{ c' }`.

Repeated staff
--------------

.. lily::
   :interactive:

   \version "2.26.0"
   \score {
     \new Staff { \time 2/4 \tempo 4=120 \repeat volta 2 { c'4 d'4 } }
     \layout {}
     \midi {}
   }

Independent placement of the same source
----------------------------------------

.. lily::
   :interactive:

   \version "2.26.0"
   \score {
     \new Staff { \time 2/4 \tempo 4=120 \repeat volta 2 { c'4 d'4 } }
     \layout {}
     \midi {}
   }

Jianpu
------

.. jianpu::
   :interactive:

   1=C
   2/4
   4=120
   R{ 1 2 }

Static block
------------

.. lily::

   { c'4 d'4 }

Legacy audio selector
---------------------

.. lily::

   \book { \score { { c'4 } \layout {} \midi {} } }
   \book { \score { { e'4 } \midi {} } }
