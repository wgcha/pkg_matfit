*KEYWORD
$ matfit chit case: termination, output, tip material, initial velocity
*CONTROL_TERMINATION
$#  endtim    endcyc     dtmin    endeng    endmas
   0.00026         0       0.0       0.0       0.0
*DATABASE_RCFORC
$#      dt    binary      lcur     ioopt
    2.6e-7         1         0         1
*DATABASE_NODOUT
$#      dt    binary      lcur     ioopt
    2.6e-7         1         0         1
*DATABASE_GLSTAT
$#      dt    binary      lcur     ioopt
    2.6e-7         1         0         1
*MAT_ELASTIC
$# tip (ro = mass / tip volume)
$#     mid        ro         e        pr        da        db         k
   90001033.3151e-10   70000.0      0.33       0.0       0.0       0.0
*INITIAL_VELOCITY_GENERATION
$#      id      styp     omega        vx        vy        vz     ivatn      icid
   9000005         2       0.0   -2500.0       0.0       0.0         0         0
$#      xc        yc        zc        nx        ny        nz     phase    irigid
       0.0       0.0       0.0       0.0       0.0       0.0         0         0
*END
