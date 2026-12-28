# HTCondor's own image, of a pool in one container: here each container has one role
FROM htcondor/mini:25.0.17-el9
RUN rm /etc/condor/config.d/00-minicondor /etc/condor/config.d/00-security
COPY pool.conf /etc/condor/config.d/10-pool.conf
COPY entrypoint.sh /entrypoint.sh
ENTRYPOINT ["bash", "/entrypoint.sh"]
